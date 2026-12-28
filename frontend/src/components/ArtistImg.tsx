import { useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Img } from "./Img";
import { useLookUp } from "./useLookUp";

const OVER: CSSProperties = { position: "absolute", inset: 0 };

/** The picture of an artist, for every place that shows one: `src`, else `also`, else the one TIDAL has
 *  for this name (what the artist page shows as well), looked up once the place is near the visible part.
 *  `fallback` stands in when there is none; without it, what lies underneath stays visible. */
export function ArtistImg({ name, src, also, fallback }: {
  name: string; src?: string | null; also?: string | null; fallback?: ReactNode;
}) {
  const [failed, setFailed] = useState<string[]>([]);
  const box = useRef<HTMLSpanElement>(null);
  const usable = [src, also].find((c): c is string => !!c && !failed.includes(c));
  const found = useLookUp(box, !usable, name);
  const show = usable ?? (found && !failed.includes(found) ? found : null);
  if (show) return <Img src={show} onFail={() => setFailed((f) => (f.includes(show) ? f : [...f, show]))} />;
  return <span ref={box} style={fallback == null ? OVER : undefined}>{fallback}</span>;
}
