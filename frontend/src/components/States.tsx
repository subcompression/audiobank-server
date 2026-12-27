import { useEffect, useRef, type ReactNode } from "react";
import { ApiError } from "../api";
import { useZone } from "../state";

/** Something could not be loaded: what happened, and a way to try again. Tries again by itself
 *  as soon as the server is back. */
export function Problem({ error, retry }: { error: Error | string; retry: () => void }) {
  const { connected } = useZone();
  const was = useRef(connected);
  useEffect(() => {
    if (connected && !was.current) retry();
    was.current = connected;
  }, [connected, retry]);
  const text = typeof error === "string" ? error : error.message;
  const gone = error instanceof ApiError && error.status === 404;
  return (
    <div className="notice problem" role="alert">
      <p>{text || "Das hat nicht geklappt."}</p>
      {!gone && <button type="button" className="btn" onClick={retry}>Erneut versuchen</button>}
    </div>
  );
}

const Loading = ({ className, children }: { className?: string; children: ReactNode }) => (
  <div className={className} role="status" aria-label="Wird geladen">{children}</div>
);
const times = (n: number) => Array.from({ length: n }, (_, i) => i);

/** Placeholders with the shape of what is coming, so nothing moves when it arrives. */
export function GridLoading({ n = 12 }: { n?: number }) {
  return (
    <Loading className="grid">
      {times(n).map((i) => (
        <div key={i} className="card" aria-hidden>
          <div className="skeleton square" /><div className="skeleton line" /><div className="skeleton line short" />
        </div>
      ))}
    </Loading>
  );
}

export function ListLoading({ n = 8 }: { n?: number }) {
  return <Loading>{times(n).map((i) => <div key={i} className="row-loading"><div className="skeleton line" /></div>)}</Loading>;
}

/** Album, mix, playlist, podcast: a cover with its title, then a list. */
export function HeroLoading() {
  return (
    <div className="page">
      <Loading>
        <div className="hero">
          <div className="cover skeleton" />
          <div><div className="skeleton line" /><div className="skeleton line short" /><div className="skeleton line short" /></div>
        </div>
      </Loading>
      <ListLoading />
    </div>
  );
}

/** A section that arrives on its own time keeps the height it had last time on this device.
 *  While it loads its content is just <Waiting />. */
export function Reserve({ name, children }: { name: string; children: ReactNode }) {
  const key = `audiobank.height.${name}.${window.innerWidth < 760 ? "phone" : "wide"}`;
  const height = Number(localStorage.getItem(key) ?? 300);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current!;
    const ro = new ResizeObserver(() => {
      if (el.querySelector(":scope > .waiting")) return;
      try {
        localStorage.setItem(key, String(Math.round(el.offsetHeight)));
      } catch {
        /* no storage: the default height stands in */
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [key]);
  return <div ref={box} className={height ? "reserve" : "reserve none"} style={{ ["--h" as string]: `${height}px` }}>{children}</div>;
}

export function Waiting() {
  return <div className="waiting" role="status" aria-label="Wird geladen"><div className="skeleton" /></div>;
}
