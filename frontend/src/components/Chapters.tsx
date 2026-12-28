import { useState } from "react";
import { api } from "../api";
import { duration } from "../format";
import { useAsync } from "../state";
import type { PodcastChapter, PodcastEpisode } from "../types";

const FEW = 6;

/** An episode's chapters to tap. `pos`: where it is playing, to mark the current one. */
export function Chapters({ ep, onPick, pos = null }: { ep: PodcastEpisode; onPick: (start: number) => void; pos?: number | null }) {
  const key = String(ep.id ?? ep.guid);
  const { data, loading, error } = useAsync((s) => (ep.has_chapters ? api.podcastChapters(ep, s) : Promise.resolve([])), [key], `chapters-${key}`);
  if (!ep.has_chapters) return null;
  if (!data) return loading || error ? <p className="small muted" role="status">{error ? "Die Kapitel lassen sich gerade nicht laden." : "Kapitel werden geladen …"}</p> : null;
  return <ChapterList key={key} chapters={data} onPick={onPick} pos={pos} />;
}

export function ChapterList({ chapters: data, onPick, pos = null }: {
  chapters: Pick<PodcastChapter, "start" | "title">[]; onPick: (start: number) => void; pos?: number | null;
}) {
  const [all, setAll] = useState(false);
  if (!data.length) return null;
  const now = pos === null ? -1 : data.reduce((found, c, i) => (c.start <= pos + 0.5 ? i : found), -1);
  // the short list keeps the current chapter in view
  const from = all || data.length <= FEW ? 0 : Math.max(0, Math.min(now - 1, data.length - FEW));
  const shown = all ? data : data.slice(from, from + FEW);
  return (
    <div className="chapters">
      <ol>
        {shown.map((c, i) => (
          <li key={from + i}>
            <button type="button" className={from + i === now ? "on" : undefined} aria-current={from + i === now || undefined}
              aria-label={`Ab ${duration(c.start)}: ${c.title}`} onClick={() => onPick(c.start)}>
              <span className="at">{duration(c.start)}</span><span>{c.title}</span>
            </button>
          </li>
        ))}
      </ol>
      {data.length > FEW && (
        <button type="button" className="link-btn more-btn" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Weniger Kapitel" : `Alle ${data.length} Kapitel`}
        </button>
      )}
    </div>
  );
}
