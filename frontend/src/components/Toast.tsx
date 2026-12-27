import { useCallback, useEffect, useRef, useState } from "react";

/** A short message that floats above the player bar and fades out by itself. */
export function useToast(ms = 3000): [string | null, (text: string, holdMs?: number) => void] {
  const [msg, setMsg] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const say = useCallback((text: string, holdMs?: number) => {
    setMsg(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(null), holdMs ?? ms);
  }, [ms]);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return [msg, say];
}

export function Toast({ msg }: { msg: string | null | undefined }) {
  return msg ? <div className="toast" role="status">{msg}</div> : null;
}
