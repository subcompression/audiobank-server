import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { heard, hush, isPhone, unhush } from "../phone";
import { useZone } from "../state";
import { notify } from "./notify";

/** Play, pause and skip for the chosen speaker. The screen answers at once; when the speaker does
 *  not, it goes back to what is true and says why. */
export function useTransport() {
  const { zoneId, status, patchStatus } = useZone();
  const [waiting, setWaiting] = useState<"next" | "previous" | null>(null);
  const playing = status?.mode === "play";

  // the new title has arrived (or never will)
  const now = `${zoneId}|${status?.playlist_cur_index}|${status?.current?.id}|${status?.current?.title}`;
  useEffect(() => setWaiting(null), [now]);
  useEffect(() => {
    if (!waiting) return;
    const t = window.setTimeout(() => setWaiting(null), 5000);
    return () => window.clearTimeout(t);
  }, [waiting]);

  const toggle = () => {
    if (!zoneId || !status) return;
    const before = status.mode;
    patchStatus({ mode: playing ? "pause" : "play" });
    const here = playing && isPhone(zoneId);
    if (here) hush();
    else if (isPhone(zoneId)) unhush();
    api.transport(zoneId, playing ? "pause" : before === "stop" ? "play" : "resume", here ? heard() : undefined).catch((e: Error) => {
      if (here) return; // it is silent, and the server is told as soon as it can be reached
      patchStatus({ mode: before });
      notify(e.message);
    });
  };
  const skip = (to: "next" | "previous") => {
    if (!zoneId) return;
    setWaiting(to);
    api.transport(zoneId, to).catch((e: Error) => {
      setWaiting(null);
      notify(e.message);
    });
  };
  const seek = (seconds: number) => {
    if (!zoneId || !status) return;
    const before = status.time;
    patchStatus({ time: seconds });
    api.seek(zoneId, seconds).catch((e: Error) => {
      patchStatus({ time: before });
      notify(e.message);
    });
  };
  return { playing, waiting, toggle, skip, seek };
}

/** A slider you can drag: shows your value at once and hands it on when the hand rests. */
export function useDrag(value: number, commit: (v: number) => void, ms: number): [number, (v: number) => void] {
  const [local, setLocal] = useState<number | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const change = (v: number) => {
    setLocal(v);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      commit(v);
      setLocal(null);
    }, ms);
  };
  return [local ?? value, change];
}
