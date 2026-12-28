import { useRef, type PointerEvent } from "react";

const THUMB = 16; // px, the browser's own thumb; its centre travels the track's width minus this
const SLOP = 4; // px the finger may tremble (or start to scroll) before the volume follows

/** The volume slider. Only its point can be grabbed: a tap, drag or scroll on the track does nothing,
 *  so a stray finger never makes the room loud. The point moves along with the finger from where it
 *  stands, it never jumps to it. The range input below stays for the keyboard and screen readers. */
export function VolumeSlider({ value, max, label, onChange }: {
  value: number; max: number; label: string; onChange: (v: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const drag = useRef<{ pointer: number; x: number; from: number; last: number; moving: boolean } | null>(null);

  const down = (e: PointerEvent<HTMLSpanElement>) => {
    if (drag.current || e.button !== 0) return;
    e.preventDefault(); // no text selection, and the focus goes to the input instead
    input.current?.focus({ preventScroll: true });
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { pointer: e.pointerId, x: e.clientX, from: value, last: value, moving: false };
  };
  const move = (e: PointerEvent) => {
    const d = drag.current;
    if (!d || d.pointer !== e.pointerId || !box.current) return;
    if (!d.moving) {
      const dx = e.clientX - d.x;
      if (Math.abs(dx) < SLOP) return;
      d.moving = true;
      d.x += Math.sign(dx) * SLOP;
    }
    const way = Math.max(1, box.current.clientWidth - THUMB);
    const v = Math.min(max, Math.max(0, Math.round(d.from + ((e.clientX - d.x) / way) * max)));
    if (v === d.last) return;
    d.last = v;
    onChange(v);
  };
  const end = (e: PointerEvent) => {
    if (drag.current?.pointer === e.pointerId) drag.current = null;
  };

  const share = max > 0 ? value / max : 0;
  return (
    <div className="vol-slider" ref={box} title={label}>
      <input ref={input} type="range" min={0} max={max} value={value} aria-label={label}
        onChange={(e) => onChange(Number(e.target.value))} />
      <span className="vol-point" aria-hidden style={{ left: `calc(${THUMB / 2}px + (100% - ${THUMB}px) * ${share})` }}
        onPointerDown={down} onPointerMove={move} onPointerUp={end} onPointerCancel={end} onLostPointerCapture={end} />
    </div>
  );
}
