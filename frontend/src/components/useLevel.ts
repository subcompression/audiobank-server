import { useCallback, useEffect, useRef, useState } from "react";
import { notify } from "./notify";

const GAP_MS = 80; // between two messages to the speaker while the finger moves
const HOLD_MS = 1500; // how long your value stays when the server never reports it

/** A volume fader: the thumb follows the finger, the speaker follows the thumb. One message is under
 *  way at a time and the newest value always wins, so nothing queues up. Until the server reports the
 *  new volume your value stays; after that the fader shows the server's again. */
export function useLevel(server: number, send: (v: number) => Promise<{ volume: number }>): [number, (v: number) => void] {
  const [local, setLocal] = useState<number | null>(null);
  const [told, setTold] = useState<number | null>(null); // what the server answered to the last message
  const next = useRef<{ v: number; send: typeof send } | null>(null);
  const busy = useRef(false);

  const pump = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    let answer: number | null = null;
    try {
      while (next.current) {
        const { v, send } = next.current;
        next.current = null;
        [{ volume: answer }] = await Promise.all([send(v), new Promise((r) => setTimeout(r, GAP_MS))]);
      }
      setTold(answer);
    } catch (e) {
      next.current = null;
      setLocal(null);
      notify((e as Error).message);
    } finally {
      busy.current = false;
    }
  }, []);

  useEffect(() => {
    if (told === null) return;
    const done = () => { setLocal(null); setTold(null); };
    if (server === told) return done();
    const t = window.setTimeout(done, HOLD_MS);
    return () => window.clearTimeout(t);
  }, [server, told]);

  const change = (v: number) => {
    setLocal(v);
    setTold(null);
    next.current = { v, send };
    void pump();
  };
  return [local ?? server, change];
}
