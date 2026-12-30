import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode, type PointerEvent, type MouseEvent } from "react";
import { api, coverUrl, imageUrl, type HeartAlbum } from "../api";
import { href } from "../router";
import { useZone } from "../state";
import { artistHref } from "./ArtistLink";
import { Bookmark, Heart, NavPlaylist, NextUp, Play, Plus, Radio } from "./icons";
import { useDialogFocus } from "./useDialogFocus";
import { NOTIFY } from "./notify";
import { usePlaylistPicker } from "./PlaylistPicker";

/** What a long press on a tile opens a menu for. */
export type MenuTarget =
  | {
      kind: "album";
      artist: string;
      title: string;
      href: string;
      cover?: string | null;
      year?: string | number | null;
      lmsAlbumId?: number | null;
      tidalUrl?: string | null;
      tidalItemId?: string | null;
    }
  | { kind: "artist"; name: string; href: string };

const albumRef = (t: { lmsAlbumId?: number | null; artist: string; title: string }): HeartAlbum =>
  t.lmsAlbumId ? { lms_album_id: t.lmsAlbumId } : { artist: t.artist, title: t.title };

/** Fired on window when an album or a title got or lost its heart. */
export const HEARTS_CHANGED = "audiobank:hearts-changed";

/** Fired on window when "Später hören" changed, so the home list can reload. */
export const LATER_CHANGED = "crate:later-changed";

export function lmsAlbumMenu(a: { id: number; album: string; artist?: string | null; artwork_track_id?: string | null; year?: string | number | null }): MenuTarget {
  return {
    kind: "album", artist: a.artist ?? "", title: a.album, href: href(`/album/lms/${a.id}`),
    cover: coverUrl(a.artwork_track_id, 300), year: a.year, lmsAlbumId: a.id,
  };
}

export function tidalAlbumMenu(a: { item_id: string; title: string; subtitle?: string | null; url?: string | null; image?: string | null }, to: string, fallbackArtist = ""): MenuTarget {
  return {
    kind: "album", artist: a.subtitle ?? fallbackArtist, title: a.title, href: to,
    cover: imageUrl(a.image, 300), tidalUrl: a.url, tidalItemId: a.item_id,
  };
}

type Open = (target: MenuTarget) => void;
const MenuContext = createContext<Open>(() => {});

export function useActionMenu(): Open {
  return useContext(MenuContext);
}

const LONG_PRESS_MS = 480;
const MOVE_TOLERANCE = 10;

/** Long press (touch/pen) or right click (mouse) opens the menu; the click after a long press is swallowed. */
export function useLongPress(target: MenuTarget | undefined) {
  const open = useActionMenu();
  const timer = useRef<number | undefined>(undefined);
  const start = useRef<{ x: number; y: number } | null>(null);
  const fired = useRef(false);
  const touch = useRef(false);
  const clear = () => {
    if (timer.current !== undefined) window.clearTimeout(timer.current);
    timer.current = undefined;
  };
  useEffect(() => clear, []);
  if (!target) return {};
  const fire = () => {
    fired.current = touch.current;
    clear();
    navigator.vibrate?.(12);
    open(target);
  };
  return {
    onPointerDown: (e: PointerEvent) => {
      fired.current = false;
      touch.current = e.pointerType !== "mouse";
      if (!touch.current) return;
      start.current = { x: e.clientX, y: e.clientY };
      clear();
      timer.current = window.setTimeout(fire, LONG_PRESS_MS);
    },
    onPointerMove: (e: PointerEvent) => {
      if (start.current && Math.hypot(e.clientX - start.current.x, e.clientY - start.current.y) > MOVE_TOLERANCE) clear();
    },
    onPointerUp: clear,
    onPointerCancel: clear,
    // Android fires contextmenu on a long press as well: one menu only, never the browser's own
    onContextMenu: (e: MouseEvent) => {
      e.preventDefault();
      if (!fired.current) fire();
    },
    onClickCapture: (e: MouseEvent) => {
      if (fired.current) {
        e.preventDefault();
        e.stopPropagation();
        fired.current = false;
      }
    },
  };
}

export function ActionMenuProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<MenuTarget | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);
  const say = useCallback((text: string) => {
    setToast(text);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 2600);
  }, []);
  useEffect(() => {
    const onNotify = (e: Event) => say((e as CustomEvent<string>).detail);
    window.addEventListener(NOTIFY, onNotify);
    return () => window.removeEventListener(NOTIFY, onNotify);
  }, [say]);
  return (
    <MenuContext.Provider value={setTarget}>
      {children}
      {target && <MenuSheet target={target} onClose={() => setTarget(null)} say={say} />}
      {toast && <div className="toast" role="status">{toast}</div>}
    </MenuContext.Provider>
  );
}

function MenuSheet({ target, onClose, say }: { target: MenuTarget; onClose: () => void; say: (t: string) => void }) {
  const { zoneId } = useZone();
  const pick = usePlaylistPicker();
  const [saved, setSaved] = useState<boolean | null>(null);
  const [loved, setLoved] = useState<boolean | null>(null);
  const artist = target.kind === "album" ? target.artist : target.name;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  useEffect(() => {
    if (target.kind !== "album") return;
    const ctl = new AbortController();
    api.laterStatus(target.artist, target.title, ctl.signal).then((r) => setSaved(r.saved), () => setSaved(false));
    api.albumHeart(albumRef(target), ctl.signal).then((r) => setLoved(r.on), () => {});
    return () => ctl.abort();
  }, [target]);

  const run = (label: string, fn: (zone: string) => Promise<unknown>, needsZone = true) => async () => {
    onClose();
    if (needsZone && !zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      await fn(zoneId ?? "");
      say(label);
    } catch (e) {
      say((e as Error).message);
    }
  };

  const dialog = useRef<HTMLDivElement>(null);
  useDialogFocus(dialog);

  const playAlbum = (cmd: "load" | "add" | "insert") => async (zone: string) => {
    if (target.kind !== "album") return;
    if (target.lmsAlbumId) return api.queueLoad(zone, cmd, { album_id: target.lmsAlbumId });
    if (target.tidalUrl || target.tidalItemId)
      return api.playTidal(zone, cmd === "load" ? "play" : cmd, { url: target.tidalUrl, item_id: target.tidalItemId ?? undefined });
    return api.playAlbumByName(zone, target.artist, target.title, cmd);
  };

  const toggleHeart = async () => {
    if (target.kind !== "album") return;
    await api.setAlbumHeart({ ...albumRef(target), href: target.href, image: target.cover, tidal_item_id: target.tidalItemId ?? undefined }, !loved);
    window.dispatchEvent(new Event(HEARTS_CHANGED));
  };

  const toggleLater = async () => {
    if (target.kind !== "album") return;
    if (saved) {
      await api.laterRemove(target.artist, target.title);
    } else {
      const year = target.year == null ? null : String(target.year);
      await api.laterAdd({ artist: target.artist, title: target.title, href: target.href, cover: target.cover ?? null, year });
    }
    window.dispatchEvent(new Event(LATER_CHANGED));
  };

  return (
    <>
      <div className="sheet-backdrop" onClick={onClose} />
      <div ref={dialog} className="sheet action-menu" role="dialog" aria-label={target.kind === "album" ? target.title : target.name}>
        <div className="grab" />
        <div className="action-head">
          <div className="ti">{target.kind === "album" ? target.title : target.name}</div>
          {target.kind === "album" && <div className="su">{target.artist}</div>}
        </div>
        {target.kind === "album" && (
          <>
            <button className="action" onClick={run("Wird abgespielt", playAlbum("load"))}><Play />Album abspielen</button>
            <button className="action" onClick={run("Läuft als Nächstes", playAlbum("insert"))}><NextUp />Als Nächstes spielen</button>
            <button className="action" onClick={run("Zur Warteschlange hinzugefügt", playAlbum("add"))}><Plus />In die Warteschlange</button>
            {(target.lmsAlbumId || target.tidalItemId) && (
              <button className="action" onClick={() => {
                onClose();
                pick([target.lmsAlbumId ? { lms_album_id: target.lmsAlbumId } : { tidal_item_id: target.tidalItemId!, album: target.title }],
                  `${target.title} · ${target.artist}`);
              }}><NavPlaylist />Zur Playlist hinzufügen</button>
            )}
            <button className="action" disabled={loved === null}
              onClick={run(loved ? "Aus den Lieblingen entfernt" : "Zu den Lieblingen hinzugefügt", toggleHeart, false)}>
              <Heart filled={!!loved} />{loved ? "Aus den Lieblingen entfernen" : "Zu den Lieblingen"}
            </button>
            <button className="action" disabled={saved === null}
              onClick={run(saved ? "Aus „Später hören“ entfernt" : "Zu „Später hören“ hinzugefügt", toggleLater, false)}>
              <Bookmark filled={!!saved} />{saved ? "Aus „Später hören“ entfernen" : "Später hören"}
            </button>
          </>
        )}
        {artist && (
          <button className="action" onClick={run("Künstler-Radio läuft", (zone) => api.artistRadio(zone, artist))}>
            <Radio />Künstler-Radio starten
          </button>
        )}
        {artist && (
          <button className="action" onClick={run("Radio aus deiner Sammlung läuft", (zone) => api.collectionRadio(zone, artist))}>
            <Radio />Radio aus meiner Sammlung
          </button>
        )}
        {target.kind === "album" ? (
          <>
            <a className="action" href={target.href} onClick={onClose}>Zum Album</a>
            <a className="action" href={artistHref({ name: target.artist })} onClick={onClose}>Zum Künstler</a>
          </>
        ) : (
          <a className="action" href={target.href} onClick={onClose}>Zum Künstler</a>
        )}
      </div>
    </>
  );
}
