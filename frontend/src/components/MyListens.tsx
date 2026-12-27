import { number } from "../format";
import type { MyListens as Listens } from "../types";

/** "Du hast Radiohead 312-mal gehört · Platz 4 deiner Künstler" (ListenBrainz, all time). */
export function MyListens({ listens, what, ofWhat }: { listens: Listens | null | undefined; what: string; ofWhat: string }) {
  if (!listens) return null;
  if (listens.count === 0) {
    return <div className="my-listens muted">Laut ListenBrainz hast du {what} noch nie gehört.</div>;
  }
  return (
    <div className="my-listens">
      Du hast {what} <b>{number(listens.count)}-mal</b> gehört
      {listens.rank != null && <> · Platz {number(listens.rank)} deiner {ofWhat}</>}
    </div>
  );
}
