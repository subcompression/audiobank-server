// Icons as monospace text: every symbol is a few characters in the app's typeface.
// Only glyphs that phones do not turn into colour emoji (no ▶ ⏸ ⏭ 🔊), so they stay plain text.
import type { CSSProperties } from "react";

type IconProps = { className?: string; style?: CSSProperties; width?: number; height?: number };

const glyph = (text: string) => ({ className, style }: IconProps) => (
  <span className={`glyph${className ? ` ${className}` : ""}`} style={style} aria-hidden>{text}</span>
);

export const Home = glyph("~");
export const Play = glyph("►");
export const Pause = glyph("||");
export const Next = glyph("►|");
export const Prev = glyph("|◄");
export const Speaker = glyph("[o]");
export const Speakers = glyph("[o][o]");
export const Volume = glyph("vol");
export const Mute = glyph("mute");
export const Lock = glyph("#");
export const Disc = glyph("(o)");
/** An open, thin-line magnifier: a hollow ring and a short handle. */
export const Search = ({ className, style }: IconProps) => (
  <svg className={`icon-search${className ? ` ${className}` : ""}`} style={style} viewBox="0 0 24 24" aria-hidden
    fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round">
    <circle cx="10.5" cy="10.5" r="6.5" />
    <path d="M15.3 15.3 20.5 20.5" />
  </svg>
);
export const Library = glyph("|||");
export const Plus = glyph("+");
export const NextUp = glyph("»");
export const Link = glyph("&");
export const Download = glyph("↓");
export const Check = glyph("✓");
/** The classic bookmark: a ribbon with a notch, outlined; filled once something is saved. */
export const Bookmark = ({ className, style, filled }: IconProps & { filled?: boolean }) => (
  <svg className={`icon-line icon-bookmark${className ? ` ${className}` : ""}`} style={style} viewBox="0 0 24 24" aria-hidden
    fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round">
    <path d="M6.5 3.5h11v17l-5.5-4.2-5.5 4.2z" />
  </svg>
);
/** A heart, outlined; filled for a favourite. */
export const Heart = ({ className, style, filled }: IconProps & { filled?: boolean }) => (
  <svg className={`icon-line${className ? ` ${className}` : ""}`} style={style} viewBox="0 0 24 24" aria-hidden
    fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round">
    <path d="M12 20.2S3.8 15.3 3.8 9.4A4.5 4.5 0 0 1 12 6.8a4.5 4.5 0 0 1 8.2 2.6c0 5.9-8.2 10.8-8.2 10.8z" />
  </svg>
);

// thin-line icons for the burger menu, same stroke as the magnifier
const line = (...d: string[]) => ({ className, style }: IconProps) => (
  <svg className={`icon-line${className ? ` ${className}` : ""}`} style={style} viewBox="0 0 24 24" aria-hidden
    fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round">
    {d.map((p) => <path key={p} d={p} />)}
  </svg>
);
export const NavSpeaker = line("M7 3.5h10v17H7z", "M12 11a3 3 0 1 1 0 6 3 3 0 0 1 0-6z", "M12 6.6v.1");
export const NavVolume = line("M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z", "M15.5 9a4.2 4.2 0 0 1 0 6", "M18 6.5a7.8 7.8 0 0 1 0 11");
export const NavMute = line("M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z", "M15.5 9.5l5 5", "M20.5 9.5l-5 5");
export const NavHome = line("M4 11.5 12 4.5l8 7", "M6 10v9.5h12V10");
export const NavNow = line("M5 14v5", "M9.5 9v10", "M14 5v14", "M18.5 11v8");
export const NavDiscover = line("M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17z", "M15.5 8.5 13.4 13.4 8.5 15.5 10.6 10.6z");
export const NavStream = line("M3 12c1.5-4 3-4 4.5 0s3 4 4.5 0 3-4 4.5 0 3 4 4.5 0");
export const NavRadio = line("M12 11.2a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6z", "M8.5 8.5a5 5 0 0 0 0 7", "M15.5 8.5a5 5 0 0 1 0 7",
  "M5.6 5.6a9 9 0 0 0 0 12.8", "M18.4 5.6a9 9 0 0 1 0 12.8");
export const NavPodcast = line("M12 3.5a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0v-5a3 3 0 0 1 3-3z", "M5.5 11a6.5 6.5 0 0 0 13 0", "M12 17.5v3");
export const NavBook = line("M12 6.5c-1.8-1.3-4.5-1.8-8-1.5v13c3.5-.3 6.2.2 8 1.5 1.8-1.3 4.5-1.8 8-1.5V5c-3.5-.3-6.2.2-8 1.5z", "M12 6.5v13");
export const NavAlbum = line("M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17z", "M12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z");
export const NavArtist = line("M12 4a3.8 3.8 0 1 1 0 7.6A3.8 3.8 0 0 1 12 4z", "M4.5 20a7.5 7.5 0 0 1 15 0");
export const NavOffline = line("M12 4v11", "M7.5 10.5 12 15l4.5-4.5", "M5 19.5h14");
/** The classic cog: eight square teeth around a ring, with a hole in the middle. */
export const Gear = line(
  "M10.27 4.50 L10.49 1.91 L13.51 1.91 L13.73 4.50 A7.7 7.7 0 0 1 16.08 5.47 L18.07 3.80 L20.20 5.93 L18.53 7.92 "
  + "A7.7 7.7 0 0 1 19.50 10.27 L22.09 10.49 L22.09 13.51 L19.50 13.73 A7.7 7.7 0 0 1 18.53 16.08 L20.20 18.07 "
  + "L18.07 20.20 L16.08 18.53 A7.7 7.7 0 0 1 13.73 19.50 L13.51 22.09 L10.49 22.09 L10.27 19.50 A7.7 7.7 0 0 1 7.92 18.53 "
  + "L5.93 20.20 L3.80 18.07 L5.47 16.08 A7.7 7.7 0 0 1 4.50 13.73 L1.91 13.51 L1.91 10.49 L4.50 10.27 A7.7 7.7 0 0 1 5.47 7.92 "
  + "L3.80 5.93 L5.93 3.80 L7.92 5.47 A7.7 7.7 0 0 1 10.27 4.50Z",
  "M12 8.8a3.2 3.2 0 1 1 0 6.4 3.2 3.2 0 0 1 0-6.4z");

/** Zone symbols to pick in the zone settings (keys as stored by the backend). */
export const ZONE_ICONS: Record<string, { label: string; icon: ReturnType<typeof line> }> = {
  streamer: { label: "Streamer", icon: line("M3.5 10 12 6l8.5 4v4L12 18l-8.5-4z", "M3.5 10 12 14l8.5-4", "M12 14v4", "M15 14.6h.01M17 13.7h.01") },
  speaker: { label: "Lautsprecher", icon: line("M7 3.5h10v17H7z", "M12 7.2h.01", "M12 11.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z") },
  speakers: { label: "Stereo", icon: line("M3 5h7v14H3z", "M14 5h7v14h-7z", "M6.5 13.5a1.8 1.8 0 1 1 0 .1", "M17.5 13.5a1.8 1.8 0 1 1 0 .1") },
  headphones: { label: "Kopfhörer", icon: line("M4 15v-3a8 8 0 0 1 16 0v3", "M4 15h3.5v5H4z", "M16.5 15H20v5h-3.5z") },
  radio: { label: "Radio", icon: line("M3.5 9h17v11h-17z", "M6 9l11-5", "M14.5 14.5a2 2 0 1 1 0 .1", "M6.5 13h4M6.5 16h4") },
  tv: { label: "Fernseher", icon: line("M3 5h18v12H3z", "M8 20.5h8", "M12 17v3.5") },
  phone: { label: "Handy", icon: line("M7.5 2.5h9v19h-9z", "M11 18.5h2") },
  computer: { label: "Computer", icon: line("M4 5h16v10H4z", "M2 19h20", "M9 15l-1 4M15 15l1 4") },
};
export const NavPlaylist =line("M4 6h12", "M4 11h12", "M4 16h7", "M16 14.5v5", "M16 14.5l3.5-1");
export const Radio = glyph("((·))");
export const Menu = glyph("≡");
export const Close = glyph("×");
