import { useEffect } from "react";
import { api, trackCover } from "../api";
import { connect, isPhone, resumeIfWanted, usePhoneState } from "../phone";
import { useZone } from "../state";

/** Keeps this device's zone alive: resume after app start, lock-screen controls (Media Session),
 *  and a banner when the browser needs a tap to start audio again. */
export function PhoneSession() {
  const { zoneId, status } = useZone();
  const phone = usePhoneState();
  const mine = isPhone(zoneId) && phone !== "off";

  useEffect(() => { resumeIfWanted(); }, []);

  // lock screen / notification: what LMS plays on this device, controls go back to LMS
  useEffect(() => {
    if (!("mediaSession" in navigator) || !mine || !zoneId) return;
    const t = status?.current;
    const art = t ? trackCover(t, 512) : null;
    navigator.mediaSession.metadata = t
      ? new MediaMetadata({
          title: t.title ?? "", artist: t.artist ?? "", album: t.album ?? "",
          artwork: art ? [{ src: new URL(art, location.href).href, sizes: "512x512" }] : [],
        })
      : null;
    navigator.mediaSession.playbackState = status?.mode === "play" ? "playing" : "paused";
    const handlers: [MediaSessionAction, () => void][] = [
      ["play", () => void api.transport(zoneId, "resume")],
      ["pause", () => void api.transport(zoneId, "pause")],
      ["nexttrack", () => void api.transport(zoneId, "next")],
      ["previoustrack", () => void api.transport(zoneId, "previous")],
    ];
    for (const [action, fn] of handlers) {
      try { navigator.mediaSession.setActionHandler(action, fn); } catch { /* unsupported action */ }
    }
  }, [mine, zoneId, status?.current?.id, status?.mode]); // eslint-disable-line react-hooks/exhaustive-deps

  // paused or another zone: no banner, the next tap anywhere reconnects quietly (see phone.ts)
  if (phone !== "needs-tap" || !isPhone(zoneId) || status?.mode !== "play") return null;
  return (
    <button className="offline phone-resume" onClick={() => void connect()}>
      Antippen, um die Wiedergabe auf diesem Gerät fortzusetzen
    </button>
  );
}
