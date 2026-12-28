import { useRef, type PointerEvent, type TouchEvent } from "react";
import { useDialogFocus } from "./useDialogFocus";

const CLOSE_DISTANCE = 110; // px pulled down
const CLOSE_SPEED = 0.6; // px per ms, a quick flick closes earlier

/** Pull a bottom sheet down to close it: by its grab bar (touch or mouse), or anywhere on it
 *  with a finger while its content is scrolled to the top. Below the threshold it springs back. */
export function useSheetDrag(onClose: () => void) {
  const sheet = useRef<HTMLDivElement>(null);
  useDialogFocus(sheet);
  const start = useRef<{ y: number; t: number } | null>(null);
  const dy = useRef(0);

  const begin = (y: number) => {
    start.current = { y, t: performance.now() };
    dy.current = 0;
    if (sheet.current) sheet.current.style.transition = "none";
  };
  const move = (y: number) => {
    if (!start.current || !sheet.current) return;
    dy.current = Math.max(0, y - start.current.y);
    sheet.current.style.transform = dy.current ? `translateY(${dy.current}px)` : "";
  };
  const end = () => {
    const s = start.current;
    const el = sheet.current;
    start.current = null;
    if (!s || !el) return;
    const speed = dy.current / Math.max(1, performance.now() - s.t);
    el.style.transition = "transform .18s ease-out";
    if (dy.current > CLOSE_DISTANCE || (dy.current > 30 && speed > CLOSE_SPEED)) {
      el.style.transform = "translateY(100%)";
      window.setTimeout(onClose, 160);
    } else {
      el.style.transform = "";
    }
  };

  return {
    sheetRef: sheet,
    // the whole sheet, for fingers: only when the list is at its top, so scrolling stays scrolling
    sheetProps: {
      onTouchStart: (e: TouchEvent) => {
        // the point of a volume slider and text fields keep their own gestures
        if ((e.target as Element).closest("input, select, textarea, .vol-point")) return;
        if ((sheet.current?.scrollTop ?? 0) <= 0) begin(e.touches[0].clientY);
      },
      onTouchMove: (e: TouchEvent) => {
        if (!start.current) return;
        if (e.touches[0].clientY < start.current.y && dy.current === 0) { start.current = null; return; } // scrolling up
        move(e.touches[0].clientY);
      },
      onTouchEnd: end,
      onTouchCancel: end,
    },
    // the grab bar, for the mouse as well
    handleProps: {
      onPointerDown: (e: PointerEvent) => {
        if (e.pointerType === "touch") return; // handled by the touch events above
        (e.target as Element).setPointerCapture(e.pointerId);
        begin(e.clientY);
      },
      onPointerMove: (e: PointerEvent) => e.pointerType !== "touch" && move(e.clientY),
      onPointerUp: (e: PointerEvent) => e.pointerType !== "touch" && end(),
    },
  };
}
