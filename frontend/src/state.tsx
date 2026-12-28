import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { isGonePhone, isPhone, phoneWanted, usePhoneState } from "./phone";
import { openedWithoutServer } from "./offline/start";
import type { PlayerStatus, ZoneOverview } from "./types";

// One app-wide state: the zone overview (zone switcher) and the status of the selected zone,
// both pushed by the backend via Server-Sent Events.

const ZONE_KEY = "linernotes.zone";

interface ZoneState {
  overview: ZoneOverview | null;
  zoneId: string | null;
  setZoneId: (id: string) => void;
  status: PlayerStatus | null;
  /** client clock (ms) when `status` arrived – for interpolating the play position */
  receivedAt: number;
  connected: boolean;
  /** no server for a while: the pages show what is kept on this device */
  away: boolean;
  error: string | null;
  /** apply an optimistic change until the next server push */
  patchStatus: (patch: Partial<PlayerStatus>) => void;
}

const Ctx = createContext<ZoneState | null>(null);

function useEventSource<T>(url: string | null, event: string, onData: (data: T) => void, onState: (ok: boolean) => void) {
  const cb = useRef(onData);
  cb.current = onData;
  const st = useRef(onState);
  st.current = onState;
  useEffect(() => {
    if (!url) return;
    let es: EventSource;
    const open = () => {
      es = new EventSource(url);
      es.addEventListener(event, (e) => {
        st.current(true);
        cb.current(JSON.parse((e as MessageEvent).data) as T);
      });
      es.addEventListener("error", () => st.current(false)); // browser reconnects by itself
    };
    open();
    // the browser may keep a page you left in memory, connections included: let go of them
    const leave = () => es.close();
    const back = (e: PageTransitionEvent) => e.persisted && open();
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", back);
    return () => {
      es.close();
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("pageshow", back);
    };
  }, [url, event]);
}

/** How closely this window follows the players. Every open stream holds one of the six connections the
 *  browser allows to the server, across all its windows. So only the window in use keeps streams open;
 *  one that is merely visible asks now and then, a hidden one not at all. */
type Follow = "live" | "poll" | "off";
const POLL_MS = 5000;

// Is the server there? A network that swallows everything (on the road without Tailscale) reports no error for
// minutes, so when the streams are silent the page asks for a sign of life itself.
const QUIET_MS = 5000;
const ANSWER_MS = 4000;
const AWAY_MS = 6000; // a short interruption does not change the page
async function answers(): Promise<boolean> {
  const ctrl = new AbortController();
  const t = window.setTimeout(() => ctrl.abort(), ANSWER_MS);
  try {
    return (await fetch("/api/health/live", { signal: ctrl.signal, cache: "no-store" })).ok;
  } catch {
    return false;
  } finally {
    window.clearTimeout(t);
  }
}
const followNow = (): Follow =>
  document.visibilityState !== "visible" ? "off" : document.hasFocus() ? "live" : "poll";

function useFollow(): Follow {
  const [follow, setFollow] = useState(followNow);
  useEffect(() => {
    const update = () => setFollow(followNow());
    window.addEventListener("focus", update);
    window.addEventListener("blur", update);
    window.addEventListener("pageshow", update);
    document.addEventListener("visibilitychange", update);
    const t = window.setInterval(update, 2000); // some app windows switch without telling the page
    return () => {
      window.clearInterval(t);
      window.removeEventListener("focus", update);
      window.removeEventListener("blur", update);
      window.removeEventListener("pageshow", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);
  return follow;
}

export function ZoneProvider({ children }: { children: ReactNode }) {
  const [overview, setOverview] = useState<ZoneOverview | null>(null);
  const [zoneId, setZoneIdState] = useState<string | null>(() => localStorage.getItem(ZONE_KEY));
  const [status, setStatus] = useState<PlayerStatus | null>(null);
  const [receivedAt, setReceivedAt] = useState(0);
  const [zonesOk, setZonesOk] = useState(true);
  const [statusOk, setStatusOk] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [away, setAway] = useState(openedWithoutServer);
  const heard = useRef(0); // when the server last gave a sign of life
  const settled = useRef(false); // the chosen zone has been seen alive

  const setZoneId = useCallback((id: string) => {
    localStorage.setItem(ZONE_KEY, id);
    setStatus(null);
    setZoneIdState(id);
  }, []);

  // music on this very device: the lock screen needs the titles even when the app is hidden
  const phone = usePhoneState();
  const phoneOn = phone !== "off" && isPhone(zoneId);
  const attention = useFollow();
  // without a server no connection is kept: hanging ones would block the question whether it is back
  const follow = away ? "off" : phoneOn ? "live" : attention;

  useEffect(() => {
    if (attention === "off") return;
    let stop = false;
    let timer = 0;
    let silentSince = 0;
    const look = async () => {
      if (away || !zonesOk || Date.now() - heard.current > QUIET_MS) {
        const asked = Date.now();
        const ok = await answers();
        if (stop) return;
        if (ok) {
          heard.current = Date.now();
          silentSince = 0;
          if (away) {
            setZonesOk(true);
            setStatusOk(true);
            setAway(false);
          }
        } else {
          silentSince ||= asked;
          if (!heard.current || Date.now() - silentSince >= AWAY_MS) setAway(true);
        }
      }
      timer = window.setTimeout(look, 2000);
    };
    void look();
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [attention, away, zonesOk]);

  useEffect(() => {
    if (follow !== "poll") return;
    let stop = false;
    const ask = async () => {
      try {
        const zones = await api.zones();
        if (stop) return;
        setOverview(zones);
        setZonesOk(true);
        if (zoneId) {
          const s = await api.status(zoneId);
          if (stop) return;
          setStatus(s);
          setReceivedAt(Date.now());
          setStatusOk(true);
        }
      } catch {
        if (!stop) setZonesOk(false);
      }
    };
    void ask();
    const t = window.setInterval(ask, POLL_MS);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [follow, zoneId]);

  useEventSource<ZoneOverview>(follow === "live" ? "/api/players/events" : null, "zones", (data) => {
    heard.current = Date.now();
    setOverview(data);
    setError(null);
  }, setZonesOk);

  // pick a zone automatically: remembered one, else a playing one, else the first connected one
  useEffect(() => {
    if (!overview) return;
    const known = overview.players.find((p) => p.playerid === zoneId);
    if (known && !isGonePhone(known)) settled.current = true;
    // a phone that was there in this session is kept: it may just have lost its connection
    if (known && settled.current) return;
    // LMS forgets this device while the app is closed and lists it again once its stream is back
    if (!known && isPhone(zoneId) && phoneWanted() && phone !== "error") return;
    const hidden = new Set(overview.settings.filter((s) => s.hidden).map((s) => s.player_id));
    const candidates = overview.players.filter((p) => !hidden.has(p.playerid) && !isGonePhone(p)); // LMS may still list a gone phone as playing
    const pick = candidates.find((p) => p.isplaying) ?? candidates.find((p) => p.connected) ?? candidates[0] ?? overview.players[0];
    if (pick && pick.playerid !== zoneId) {
      settled.current = false;
      setZoneId(pick.playerid);
    }
  }, [overview, zoneId, setZoneId, phone]);

  useEventSource<PlayerStatus>(
    zoneId && follow === "live" ? `/api/players/${encodeURIComponent(zoneId)}/events` : null,
    "status",
    (data) => {
      heard.current = Date.now();
      setStatus(data);
      setReceivedAt(Date.now());
    },
    setStatusOk,
  );

  // a fallback fetch so the first paint does not wait for the stream
  useEffect(() => {
    if (!zoneId || away) return;
    let cancelled = false;
    api.status(zoneId).then(
      (s) => {
        if (!cancelled) {
          setStatus((prev) => prev ?? s);
          setReceivedAt((prev) => prev || Date.now());
        }
      },
      (e: Error) => !cancelled && setError(e.message),
    );
    return () => {
      cancelled = true;
    };
  }, [zoneId, away]);

  const patchStatus = useCallback((patch: Partial<PlayerStatus>) => {
    setStatus((s) => (s ? { ...s, ...patch } : s));
    if ("time" in patch) setReceivedAt(Date.now());
  }, []);

  const value = useMemo<ZoneState>(
    () => ({ overview, zoneId, setZoneId, status, receivedAt, connected: zonesOk && statusOk && !away, away, error, patchStatus }),
    [overview, zoneId, setZoneId, status, receivedAt, zonesOk, statusOk, away, error, patchStatus],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useZone(): ZoneState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useZone outside ZoneProvider");
  return v;
}

/** Current play position, interpolated between server pushes. */
export function usePosition(): number {
  const { status, receivedAt } = useZone();
  const [, tick] = useState(0);
  const playing = status?.mode === "play";
  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => tick((n) => n + 1), 500);
    return () => clearInterval(t);
  }, [playing]);
  if (!status || status.time == null) return 0;
  const elapsed = playing ? (Date.now() - receivedAt) / 1000 : 0;
  const pos = status.time + elapsed;
  return status.duration ? Math.min(pos, status.duration) : pos;
}

// ------------------------------------------------------------ data hook

export interface Async<T> {
  data: T | null;
  error: Error | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch on mount/when deps change; aborts stale requests. */
// Last answer per cacheKey: a page you come back to shows at once in its old shape (so going back
// lands where you were) and is refreshed in the background.
const lastData = new Map<string, unknown>();

export function useAsync<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[], cacheKey?: string): Async<T> {
  const [state, setState] = useState<{ data: T | null; error: Error | null; loading: boolean }>(() => ({
    data: cacheKey && lastData.has(cacheKey) ? (lastData.get(cacheKey) as T) : null,
    error: null,
    loading: true,
  }));
  const [nonce, setNonce] = useState(0);
  const reload = useCallback(() => setNonce((n) => n + 1), []);
  useEffect(() => {
    const ctrl = new AbortController();
    setState((s) => ({
      data: cacheKey && lastData.has(cacheKey) ? (lastData.get(cacheKey) as T) : s.data,
      loading: true,
      error: null,
    }));
    fn(ctrl.signal).then(
      (data) => {
        if (ctrl.signal.aborted) return;
        if (cacheKey) {
          lastData.delete(cacheKey); // newest last, so the oldest goes first
          lastData.set(cacheKey, data);
          if (lastData.size > 80) lastData.delete(lastData.keys().next().value!);
        }
        setState({ data, error: null, loading: false });
      },
      (error: Error) => !ctrl.signal.aborted && error.name !== "AbortError" && setState({ data: cacheKey && lastData.has(cacheKey) ? (lastData.get(cacheKey) as T) : null, error, loading: false }),
    );
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);
  return { ...state, reload };
}

/** Editorial data is filled in the background: re-fetch while sources are pending. */
export function useEditorialPolling(sources: Record<string, { status: string }> | undefined, reload: () => void) {
  const attempts = useRef(0);
  const pending = !!sources && Object.values(sources).some((s) => s.status === "pending");
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  useEffect(() => {
    // 3 s, 4.5 s, 6.8 s … capped at 30 s; gives up after ~10 min (scrapers are deliberately slow)
    if (!pending || attempts.current >= 25) return;
    const delay = Math.min(3000 * 1.5 ** attempts.current, 30000);
    const t = setTimeout(() => {
      attempts.current += 1;
      reloadRef.current();
    }, delay);
    return () => clearTimeout(t);
  }, [pending, sources]);
}
