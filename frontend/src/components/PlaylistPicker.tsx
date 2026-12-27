import { createContext, useCallback, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, coverUrl, imageUrl } from "../api";
import type { OwnPlaylist, PlaylistItemIn } from "../types";
import { NavPlaylist, Plus } from "./icons";
import { Img } from "./Img";
import { Problem } from "./States";
import { useSheetDrag } from "./useSheetDrag";

/** Fired on window when a playlist of the user's own changed, so lists and the menu reload. */
export const PLAYLISTS_CHANGED = "audiobank:playlists-changed";

/** A cover of a playlist item: "cover:<id>" (library) or an LMS-relative path (TIDAL). */
export function itemCover(image: string | null | undefined, size = 200): string | null {
  if (!image) return null;
  if (image.startsWith("cover:")) return coverUrl(image.slice(6), size);
  return imageUrl(image, size);
}

type Request = { items: PlaylistItemIn[]; label: string };
type Open = (items: PlaylistItemIn[], label: string) => void;
const PickerContext = createContext<Open>(() => {});

/** Opens the "Zur Playlist hinzufügen" sheet for titles, an album or a TIDAL playlist. */
export function usePlaylistPicker(): Open {
  return useContext(PickerContext);
}

export function PlaylistPickerProvider({ children }: { children: ReactNode }) {
  const [req, setReq] = useState<Request | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const say = useCallback((text: string) => {
    setToast(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast(null), 2600);
  }, []);
  const open = useCallback<Open>((items, label) => setReq({ items, label }), []);
  return (
    <PickerContext.Provider value={open}>
      {children}
      {req && <PickerSheet req={req} onClose={() => setReq(null)} say={say} />}
      {toast && <div className="toast" role="status">{toast}</div>}
    </PickerContext.Provider>
  );
}

function PickerSheet({ req, onClose, say }: { req: Request; onClose: () => void; say: (t: string) => void }) {
  const [lists, setLists] = useState<OwnPlaylist[] | null>(null);
  const [failed, setFailed] = useState<Error | null>(null);
  const [round, setRound] = useState(0);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const drag = useSheetDrag(onClose);

  useEffect(() => {
    const ctl = new AbortController();
    api.playlists(ctl.signal).then(setLists, (e: Error) => !ctl.signal.aborted && setFailed(e));
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => { ctl.abort(); window.removeEventListener("keydown", onKey); };
  }, [onClose, round]);

  const done = (text: string) => {
    window.dispatchEvent(new Event(PLAYLISTS_CHANGED));
    onClose();
    say(text);
  };
  const addTo = async (p: OwnPlaylist) => {
    setBusy(true);
    try {
      const r = await api.addToPlaylist(p.id, req.items);
      done(r.added === 1 ? `Zu „${p.name}“ hinzugefügt` : `${r.added} Titel zu „${p.name}“ hinzugefügt`);
    } catch (e) {
      say((e as Error).message);
      setBusy(false);
    }
  };
  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      const r = await api.createPlaylist(name.trim(), req.items);
      done(`Playlist „${r.name}“ angelegt · ${r.added} Titel`);
    } catch (err) {
      say((err as Error).message);
      setBusy(false);
    }
  };

  return (
    <>
      <div className="sheet-backdrop" onClick={onClose} />
      <div className="sheet action-menu playlist-picker" role="dialog" aria-label="Zur Playlist hinzufügen"
        ref={drag.sheetRef} {...drag.sheetProps}>
        <div className="grab-area" {...drag.handleProps} aria-hidden><div className="grab" /></div>
        <div className="action-head">
          <div className="ti">Zur Playlist hinzufügen</div>
          <div className="su">{req.label}</div>
        </div>
        <form className="picker-new" onSubmit={create}>
          <input type="text" placeholder="Neue Playlist …" value={name} maxLength={200}
            onChange={(e) => setName(e.target.value)} aria-label="Name der neuen Playlist" enterKeyHint="done" />
          <button type="submit" className="btn primary" disabled={busy || !name.trim()}><Plus /> Anlegen</button>
        </form>
        {failed && <Problem error={failed} retry={() => { setFailed(null); setRound((n) => n + 1); }} />}
        {lists === null && !failed && <p className="small muted">Lädt …</p>}
        {lists?.map((p) => (
          <button key={p.id} type="button" className="action picker-row" disabled={busy} onClick={() => addTo(p)}>
            <span className="picker-cover">
              <Img src={itemCover(p.images[0], 100)} fallback={<NavPlaylist />} />
            </span>
            <span className="picker-main">
              <span className="ti">{p.name}</span>
              <span className="small muted">{p.count} Titel</span>
            </span>
          </button>
        ))}
        {lists?.length === 0 && <p className="small muted">Noch keine Playlists. Gib oben einen Namen ein.</p>}
      </div>
    </>
  );
}

/** The "+" at the end of a title row: put this one title into a playlist. */
export function AddToPlaylistButton({ item, label }: { item: PlaylistItemIn; label: string }) {
  const pick = usePlaylistPicker();
  return (
    <button type="button" className="icon-btn row-add" aria-label={`${label} zu einer Playlist hinzufügen`}
      title="Zur Playlist hinzufügen"
      onClick={(e) => { e.stopPropagation(); pick([item], label); }}
      onKeyDown={(e) => e.stopPropagation()}>
      <Plus />
    </button>
  );
}