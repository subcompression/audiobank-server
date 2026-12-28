import { formatBytes } from "../offline/store";
import { openPhoneEpisodes, phoneCanKeep, phoneInPage, playOnPhone, removeFromPhone, usePhoneEpisodes, type PhoneEpisode } from "../phoneEpisodes";
import { Play } from "./icons";
import { Toast, useToast } from "./Toast";

/** In the Android app: keep an episode or audiobook on the phone, for listening without a connection. */
export function PhoneButtons({ id, title, save }: { id: number | null; title: string; save: () => Promise<void> }) {
  const kept = usePhoneEpisodes()?.find((e) => e.id === id && e.title === title);
  const [msg, say] = useToast();
  if (!phoneCanKeep() || id === null) return null;
  const load = () => save().catch((e: Error) => say(e.message));
  if (!kept) {
    return (
      <>
        <button className="btn" onClick={load}>Aufs Handy laden</button>
        <Toast msg={msg} />
      </>
    );
  }
  if (kept.state === "ready") {
    return (
      <>
        <button className="btn" onClick={() => playOnPhone(id)}><Play /> Vom Handy abspielen</button>
        <button className="btn" onClick={() => removeFromPhone(id)}>Vom Handy entfernen ({formatBytes(kept.bytes)})</button>
      </>
    );
  }
  if (kept.state === "error") {
    return (
      <>
        <button className="btn" onClick={load}>Noch einmal aufs Handy laden</button>
        <button className="btn" onClick={() => removeFromPhone(id)}>Vom Handy entfernen</button>
        <span className="small muted" role="status">Das Laden hat nicht geklappt.</span>
        <Toast msg={msg} />
      </>
    );
  }
  const done = kept.total > 0 ? ` ${Math.floor((kept.bytes / kept.total) * 100)} %` : "";
  return (
    <button className="btn" onClick={() => removeFromPhone(id)}>
      {kept.state === "waiting" ? "Wartet auf Netz" : "Lädt aufs Handy"}{done && `:${done}`} · Abbrechen
    </button>
  );
}

/** How much is kept, and the way to the app's page that plays it. */
export function OnThisPhone({ only, open }: { only: (e: PhoneEpisode) => boolean; open: string }) {
  const kept = usePhoneEpisodes()?.filter(only);
  if (!kept?.length) return null;
  return (
    <section>
      <h2 className="h-section">Auf diesem Handy <span className="count">{kept.length} · {formatBytes(kept.reduce((n, e) => n + e.bytes, 0))}</span></h2>
      {phoneInPage ? <a className="btn" href="#/offline">{open}</a> : <button className="btn" onClick={openPhoneEpisodes}>{open}</button>}
    </section>
  );
}
