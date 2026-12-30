import { Children, useRef, type ReactNode } from "react";
import { usePageState } from "../router";

/** From more than this many tiles on, a row can be folded open. */
const FOLD_FROM = 10;

/** A row of tiles that scrolls sideways. A long one has a button that folds it open into a grid going down.
 *  `name` (unique on the page) keeps it open when you come back; `max` caps the closed row only.
 *  `fold={false}`: the section already links to a page with everything ("Alle ansehen"). */
export function TileRow({ name, className = "row-scroll", max, fold = true, children }: {
  name: string; className?: string; max?: number; fold?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = usePageState(`row-${name}`, false);
  const box = useRef<HTMLDivElement>(null);
  const tiles = Children.toArray(children);
  const long = fold && tiles.length > FOLD_FROM;
  const isOpen = open && long;
  const toggle = () => {
    setOpen(!isOpen);
    // closing from the bottom of a long grid: back to the row, not somewhere further down the page
    if (isOpen) requestAnimationFrame(() => {
      const el = box.current;
      if (el && el.getBoundingClientRect().top < 0) el.scrollIntoView({ block: "start" });
    });
  };
  return (
    <div ref={box} className="tile-row">
      <div className={isOpen ? `${className} row-open` : className}>{isOpen ? tiles : tiles.slice(0, max)}</div>
      {long && (
        <div className="btn-row">
          <button type="button" className="btn" aria-expanded={isOpen} onClick={toggle}>{isOpen ? "Zuklappen" : "Aufklappen"}</button>
        </div>
      )}
    </div>
  );
}
