import { useEffect, type RefObject } from "react";

/** Keyboard and screen reader follow a dialog: focus goes in when it opens, Tab stays inside,
 *  and on closing it returns to where it was. */
export function useDialogFocus(ref: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const before = document.activeElement as HTMLElement | null;
    el.tabIndex = -1;
    if (!el.contains(before)) el.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const stops = [...el.querySelectorAll<HTMLElement>("a[href], button, input, select, summary")]
        .filter((x) => !(x as HTMLButtonElement).disabled && x.offsetParent !== null);
      if (!stops.length) return;
      const now = document.activeElement;
      const end = e.shiftKey ? stops[0] : stops[stops.length - 1];
      if (now === end || (e.shiftKey && now === el)) {
        e.preventDefault();
        (e.shiftKey ? stops[stops.length - 1] : stops[0]).focus();
      }
    };
    el.addEventListener("keydown", onKey);
    return () => {
      el.removeEventListener("keydown", onKey);
      before?.focus?.({ preventScroll: true });
    };
  }, [ref]);
}
