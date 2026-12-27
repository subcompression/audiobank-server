import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePageState } from "../router";

/** A long text: its first lines, then "Mehr anzeigen". The button is only there when something is cut off.
 *  `name` keeps it open when you come back to the page. */
export function More({ name, lines = 5, className, children }: {
  name: string; lines?: number; className?: string; children: ReactNode;
}) {
  const [open, setOpen] = usePageState(`more-${name}`, false);
  const [cut, setCut] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el || open) return;
    const measure = () => {
      const first = el.firstElementChild;
      setCut(el.children.length > 1 || (!!first && first.scrollHeight > first.clientHeight + 2));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [open, children]);
  return (
    <div className="more">
      <div ref={box} className={`${className ?? ""}${open ? "" : " short"}`} style={{ ["--lines" as string]: lines }}>{children}</div>
      {(cut || open) && (
        <button type="button" className="link-btn more-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Weniger anzeigen" : "Mehr anzeigen"}
        </button>
      )}
    </div>
  );
}
