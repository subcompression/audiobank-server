import type { Review, SignalPath } from "./types";

export function duration(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds) || seconds < 0) return "–:––";
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

const CODECS: Record<string, string> = {
  flc: "FLAC", flac: "FLAC", alc: "ALAC", wav: "WAV", aif: "AIFF", aiff: "AIFF", mp3: "MP3", mp4: "AAC",
  aac: "AAC", ogg: "Vorbis", ops: "Opus", dsf: "DSD", dff: "DSD", wvp: "WavPack", ape: "APE",
};

export function signalChips(sig: SignalPath | undefined, source: string | undefined): string[] {
  if (!sig) return [];
  const chips: string[] = [];
  if (source === "tidal") chips.push("TIDAL");
  if (sig.codec) chips.push(CODECS[sig.codec] ?? sig.codec.toUpperCase());
  if (sig.bit_depth && sig.sample_rate) chips.push(`${sig.bit_depth} bit / ${khz(sig.sample_rate)}`);
  else if (sig.sample_rate) chips.push(khz(sig.sample_rate));
  if (!sig.lossless && sig.bitrate) chips.push(sig.bitrate.replace("kb/s", " kbit/s").replace("kbps", " kbit/s"));
  if (sig.hires) chips.push("Hi-Res");
  return chips;
}

function khz(hz: number): string {
  const k = hz / 1000;
  return `${Number.isInteger(k) ? k : k.toFixed(1).replace(".", ",")} kHz`;
}

export const REPLAY_GAIN_MODES: Record<number, string> = { 0: "aus", 1: "Track", 2: "Album", 3: "Smart" };

export function replayGain(db: number | null | undefined): string | null {
  if (db == null || db === 0) return null;
  return `${db > 0 ? "+" : "−"}${Math.abs(db).toFixed(1).replace(".", ",")} dB`;
}

export const SOURCE_NAMES: Record<string, string> = {
  pitchfork: "Pitchfork",
  uncut: "Uncut",
  wikipedia_album: "Wikipedia",
  musicbrainz: "MusicBrainz",
  musicbrainz_credits: "MusicBrainz",
  musicbrainz_artist: "MusicBrainz",
  musicbrainz_appearances: "MusicBrainz",
  wikipedia: "Wikipedia",
  listenbrainz: "ListenBrainz",
};

export const ACCOLADES: Record<string, string> = {
  best_new_music: "Best New Music",
  best_new_reissue: "Best New Reissue",
};

/** Native scale of the source, as printed by the magazine. */
export function reviewScore(r: Review): { value: string; scale: string; stars?: number } | null {
  if (r.score == null || r.score_max == null) return null;
  if (r.score_max === 5) {
    return { value: r.score.toFixed(r.score % 1 ? 1 : 0).replace(".", ","), scale: "/ 5", stars: r.score };
  }
  return { value: r.score.toFixed(1).replace(".", ","), scale: `/ ${r.score_max}` };
}

export const ROLE_NAMES: Record<string, string> = {
  producer: "Produktion",
  composer: "Komposition",
  lyricist: "Text",
  arranger: "Arrangement",
  conductor: "Dirigat",
  performer: "Mitwirkende",
  vocal: "Gesang",
  instrument: "Instrumente",
  engineer: "Aufnahme",
  mix: "Mischung",
  mastering: "Mastering",
  programming: "Programmierung",
  remixer: "Remix",
};

export function roleName(role: string): string {
  return ROLE_NAMES[role] ?? role.charAt(0).toUpperCase() + role.slice(1);
}

export function number(n: number | null | undefined): string {
  return n == null ? "–" : n.toLocaleString("de-DE");
}

export function dateRange(begin: string | null, end: string | null): string {
  const fmt = (d: string) => {
    const [y, m, day] = d.split("-");
    if (day) return `${Number(day)}.${Number(m)}.${y}`;
    if (m) return `${Number(m)}/${y}`;
    return y;
  };
  if (begin && end && begin !== end) return `${fmt(begin)} – ${fmt(end)}`;
  return begin ? fmt(begin) : end ? fmt(end) : "";
}
