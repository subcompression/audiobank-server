import { useEffect, useState, type RefObject } from "react";
import { lookUpPicture } from "../lookup";

/** The picture found by name (library, then TIDAL) while `wanted`, asked for once `box` is near the
 *  visible part. */
export function useLookUp(
  box: RefObject<HTMLElement | null>, wanted: boolean, name?: string | null, title?: string | null,
): string | null {
  const [found, setFound] = useState<{ key: string; url: string | null } | null>(null);
  const key = `${name ?? ""}\n${title ?? ""}`;
  const lookUp = wanted && !!name && found?.key !== key;
  useEffect(() => {
    if (!lookUp || !name || !box.current) return;
    let gone = false;
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.disconnect();
      lookUpPicture(name, title).then((url) => { if (!gone) setFound({ key, url }); }, () => undefined);
    }, { rootMargin: "100px" });
    seen.observe(box.current);
    return () => { gone = true; seen.disconnect(); };
  }, [lookUp, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return found?.key === key ? found.url : null;
}
