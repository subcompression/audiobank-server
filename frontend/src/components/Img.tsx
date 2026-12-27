import { useEffect, useRef, useState, type ReactNode } from "react";
import { phoneActive } from "../phone";

// Every picture of the app goes through one queue. Browsers allow six connections to the server at a
// time, shared by all open windows. Hundreds of covers asked for at once would block each other and
// everything else, so only pictures near the visible part are requested, a few at a time.

const MAX_AT_ONCE = 3;
const MAX_SLOW = 2; // pictures the server may have to look up first
const GIVE_UP_MS = 15000;
const TRIES = 3;
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";

type Job = { slow: boolean; start: () => void };

const waiting: Job[] = [];
const running = new Set<Job>();
const loaded = new Set<string>(); // shown before in this session: comes from the browser cache
const missing = new Set<string>(); // the server only has its stand-in picture for these

function pump() {
  const max = phoneActive() ? 2 : MAX_AT_ONCE; // the music stream to this device needs connections too
  for (let i = 0; i < waiting.length && running.size < max; ) {
    const job = waiting[i];
    if (job.slow && [...running].filter((j) => j.slow).length >= MAX_SLOW) {
      i++;
      continue;
    }
    waiting.splice(i, 1);
    running.add(job);
    job.start();
  }
}
function enqueue(job: Job) {
  if (!running.has(job) && !waiting.includes(job)) waiting.push(job);
  pump();
}
function withdraw(job: Job) {
  const i = waiting.indexOf(job);
  if (i >= 0) waiting.splice(i, 1);
}
function finish(job: Job) {
  withdraw(job);
  if (running.delete(job)) pump();
}

const watchers = new WeakMap<Element, (near: boolean) => void>();
const observer = new IntersectionObserver(
  (entries) => entries.forEach((e) => watchers.get(e.target)?.(e.isIntersecting)),
  // scrollMargin: the same head start inside rows that scroll sideways
  { rootMargin: "300px", scrollMargin: "200px" } as IntersectionObserverInit,
);

let probe: CanvasRenderingContext2D | null = null;
/** Lyrion answers with a drawing of its own when there is no picture: grey and see-through all over,
 *  which no cover is. */
function isStandIn(img: HTMLImageElement): boolean {
  probe ??= Object.assign(document.createElement("canvas"), { width: 8, height: 8 }).getContext("2d", { willReadFrequently: true });
  if (!probe) return false;
  probe.clearRect(0, 0, 8, 8);
  probe.drawImage(img, 0, 0, 8, 8);
  const d = probe.getImageData(0, 0, 8, 8).data;
  for (let i = 0; i < d.length; i += 4) {
    if (d[i + 3] > 250 || Math.abs(d[i] - d[i + 1]) > 6 || Math.abs(d[i] - d[i + 2]) > 6) return false;
  }
  return true;
}

interface Props {
  src: string | null | undefined;
  alt?: string;
  className?: string;
  /** shown instead when there is no picture or it does not load */
  fallback?: ReactNode;
  onFail?: () => void;
}

export function Img({ src, fallback = null, ...rest }: Props) {
  if (!src) return <>{fallback}</>;
  return <QueuedImg key={src} src={src} fallback={fallback} {...rest} />;
}

function QueuedImg({ src, alt = "", className, fallback, onFail }: Props & { src: string }) {
  const direct = !src.startsWith("/api/"); // blob: and data: pictures are already on this device
  const [show, setShow] = useState(direct || loaded.has(src));
  const [failed, setFailed] = useState(missing.has(src));
  const el = useRef<HTMLImageElement>(null);
  const job = useRef<Job | null>(null);
  const fail = useRef(onFail);
  fail.current = onFail;

  useEffect(() => {
    if (failed) fail.current?.();
  }, [failed]);

  useEffect(() => {
    const img = el.current;
    if (!img || show) return;
    let timer: number | undefined;
    let tries = 0;
    let near = false;
    const mine: Job = {
      slow: !src.startsWith("/api/lms/"),
      start: () => {
        setShow(true);
        tries += 1;
        timer = window.setTimeout(() => {
          if (!running.has(mine)) return;
          setShow(false); // ends the request
          finish(mine);
          if (tries >= TRIES) setFailed(true);
          else if (near) enqueue(mine);
        }, GIVE_UP_MS);
      },
    };
    job.current = mine;
    watchers.set(img, (n) => {
      near = n;
      if (n) enqueue(mine);
      else withdraw(mine);
    });
    observer.observe(img);
    return () => {
      window.clearTimeout(timer);
      observer.unobserve(img);
      job.current = null;
      finish(mine);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src]);

  if (failed) return <>{fallback}</>;
  const done = () => {
    if (el.current) observer.unobserve(el.current);
    if (job.current) finish(job.current);
  };
  return (
    <img ref={el} src={show ? src : BLANK} alt={show ? alt : ""} className={className} decoding="async"
      onLoad={(e) => {
        if (!show || e.currentTarget.src === BLANK) return;
        done();
        if (src.startsWith("/api/lms/") && isStandIn(e.currentTarget)) {
          missing.add(src);
          setFailed(true);
        } else {
          loaded.add(src);
        }
      }}
      onError={() => {
        if (!show) return;
        done();
        loaded.delete(src);
        setFailed(true);
      }} />
  );
}
