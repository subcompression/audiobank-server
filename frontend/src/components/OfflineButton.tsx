import { cancel, download, formatBytes, remove, useOffline } from "../offline/store";
import { Download, Check } from "./icons";

/** "Offline speichern" on a library album: progress while loading, remove when saved. */
export function OfflineButton({ albumId }: { albumId: number }) {
  const { albums, jobs } = useOffline();
  const saved = albums.get(albumId);
  const job = jobs.get(albumId);

  if (saved) {
    return (
      <>
        <a className="btn offline-saved" href="#/offline" title="Auf diesem Gerät">
          <Check /> Offline · {formatBytes(saved.bytes)}
        </a>
        <button className="btn ghost" onClick={() => { if (confirm(`„${saved.title}“ von diesem Gerät löschen?`)) void remove(albumId); }}>
          Vom Gerät löschen
        </button>
      </>
    );
  }
  if (job && !job.error) {
    const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
    return (
      <button className="btn offline-progress" onClick={() => cancel(albumId)} title={job.total ? `${job.done} von ${job.total} Titeln, ${formatBytes(job.bytes)}` : undefined}>
        <Download /> {job.total ? `Lädt ${pct} %` : "Startet …"} · Abbrechen
        <span className="btn-progress" style={{ width: `${pct}%` }} />
      </button>
    );
  }
  return (
    <>
      <button className="btn" onClick={() => void download(albumId)}><Download /> Offline speichern</button>
      {job?.error && <span className="small offline-error" role="status">{job.error}</span>}
    </>
  );
}
