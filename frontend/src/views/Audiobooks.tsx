import { Fragment, useEffect } from "react";
import { api, coverUrl } from "../api";
import { AlbumCard, ArtistLinks, Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { attempt, notify, usePlayer } from "../components/notify";
import { OnThisPhone, PhoneButtons } from "../components/PhoneButtons";
import { GridLoading, HeroLoading, Problem } from "../components/States";
import { Check, NavAlbum, Play } from "../components/icons";
import { duration } from "../format";
import { cancelBook, isBook, saveBookToPhone, usePreparing } from "../phoneEpisodes";
import { goBack, href } from "../router";
import { useAsync, useZone } from "../state";
import type { Audiobook, AudiobookDetail } from "../types";
import { minutes } from "./Podcasts";

// Audiobooks: albums with such a genre, or marked by hand on the album page. The server notes where
// each one was left, in any room, and "Weiterhören" goes on there.

const REFRESH_MS = 15000;

const begun = (b: Audiobook) => !b.finished && b.elapsed_s > 0;

function left(b: Audiobook): string {
  if (b.finished) return "gehört";
  return begun(b) ? `noch ${minutes(b.duration_s - b.elapsed_s)}` : minutes(b.duration_s);
}

function Progress({ book }: { book: Audiobook }) {
  if (!begun(book) || !book.duration_s) return null;
  return <div className="pod-progress" aria-hidden><span style={{ width: `${(book.elapsed_s / book.duration_s) * 100}%` }} /></div>;
}

function usePlayBook(after: () => void) {
  const player = usePlayer();
  return async (b: Audiobook, index?: number) => {
    const ok = await player((zone) => api.playAudiobook(zone, b.id, index), begun(b) && index === undefined ? "Geht weiter" : undefined);
    if (ok) after();
  };
}

export function AudiobooksView() {
  const { data, error, loading, reload } = useAsync((s) => api.audiobooks(s), [], "audiobooks");
  const play = usePlayBook(reload);
  const groups: [string, Audiobook[]][] = [
    ["Weiterhören", (data ?? []).filter(begun)],
    ["Noch nicht angefangen", (data ?? []).filter((b) => !b.finished && !begun(b))],
    ["Gehört", (data ?? []).filter((b) => b.finished)],
  ];
  return (
    <div className="page">
      <h1 className="h-display">Hörbücher</h1>
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading n={6} />}
      {data?.length === 0 && <p className="muted">Noch keine Hörbücher in deiner Bibliothek.</p>}
      {groups.map(([name, books]) => books.length > 0 && (
        <section key={name}>
          <h2 className="h-section">{name}</h2>
          <div className="grid">
            {books.map((b) => (
              <div className="book-card" key={b.id}>
                <AlbumCard to={href(`/audiobook/${b.id}`)} cover={<Cover src={coverUrl(b.coverid, 400)} alt={b.title} />}
                  title={b.title} artist={<ArtistLinks name={b.author} lmsIds={b.artist_id} />}
                  extra={<>{left(b)}<Progress book={b} /></>} />
                <button type="button" className="pod-play" onClick={() => void play(b)}
                  aria-label={`${b.title} ${begun(b) ? "weiterhören" : "abspielen"}`}
                  title={begun(b) ? "Weiterhören" : "Abspielen"}><Play width={16} height={16} /></button>
              </div>
            ))}
          </div>
        </section>
      ))}
      <OnThisPhone only={isBook} open="Gespeicherte Hörbücher öffnen" />
      {data && (
        <p className="small muted book-hint">
          Fehlt eins? Öffne das Album und wähle unter „Mehr“ den Punkt „Als Hörbuch behandeln“.
        </p>
      )}
    </div>
  );
}

/** The server first makes one file of the whole book, then the app downloads it. */
function BookOnPhone({ book }: { book: AudiobookDetail }) {
  const preparing = usePreparing(book.id);
  if (preparing && !preparing.error) {
    return (
      <button className="btn" onClick={() => cancelBook(book.id)}>
        Wird vorbereitet: {Math.floor((preparing.done / Math.max(1, preparing.total)) * 100)} % · Abbrechen
      </button>
    );
  }
  return (
    <>
      <PhoneButtons id={book.phone_id} title={book.title} save={() => saveBookToPhone(book)} />
      {preparing?.error && <span className="small muted" role="status">{preparing.error}</span>}
    </>
  );
}

export function AudiobookView({ id }: { id: string }) {
  const { data: book, error, loading, reload } = useAsync((s) => api.audiobook(id, s), [id], `audiobook-${id}`);
  const { status } = useZone();
  const play = usePlayBook(reload);
  useEffect(() => {
    const t = window.setInterval(() => document.visibilityState === "visible" && reload(), REFRESH_MS);
    return () => window.clearInterval(t);
  }, [reload]);

  if (!book) return loading ? <HeroLoading /> : <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const discs = new Set(book.tracks.map((t) => t.disc)).size;
  const here = book.tracks[book.track_index];
  const at = [discs > 1 && `CD ${here?.disc}`, `Titel ${here?.tracknum ?? book.track_index + 1}`, duration(book.position_s)].filter(Boolean).join(", ");
  const setFinished = async (finished: boolean) => {
    if (await attempt(() => api.setAudiobookFinished(book.id, finished))) reload();
  };
  const toMusic = async () => {
    if (await attempt(() => api.markAudiobook(book.album_ids[0], false))) {
      notify("Zählt jetzt als Musik");
      if (window.location.hash.startsWith("#/audiobook")) goBack("#/audiobooks");
      else window.location.reload();
    }
  };

  return (
    <div className="page">
      <div className="hero">
        <Cover src={coverUrl(book.coverid, 800)} alt={book.title} />
        <div>
          <div className="kicker">Hörbuch{book.source === "tidal" ? " · TIDAL" : ""}</div>
          <h1 className="h-display">{book.title}</h1>
          <div className="byline"><ArtistLinks name={book.author} lmsIds={book.artist_id} /></div>
          <div className="meta" style={{ marginTop: 10 }}>
            {book.year && <span>{book.year}</span>}
            {discs > 1 && <span>{discs} CDs</span>}
            <span>{minutes(book.duration_s)}</span>
          </div>
          {begun(book) && <p className="book-at">{left(book)} · {at}</p>}
          {book.finished && <p className="book-at">Gehört</p>}
          <Progress book={book} />
          <div className="btn-row">
            <button className="btn primary" onClick={() => void play(book)}><Play /> {begun(book) ? "Weiterhören" : "Abspielen"}</button>
            {begun(book) && <button className="btn" onClick={() => void play(book, 0)}>Von vorn</button>}
            <BookOnPhone book={book} />
            <button className="btn" onClick={() => void setFinished(!book.finished)}>
              <Check /> {book.finished ? "Als ungehört markieren" : "Als gehört markieren"}
            </button>
            <button className="btn" onClick={() => void toMusic()}><NavAlbum /> Als Musik behandeln</button>
          </div>
        </div>
      </div>
      <ul className="list">
        {book.tracks.map((t, i) => (
          <Fragment key={String(t.id)}>
            {discs > 1 && (i === 0 || t.disc !== book.tracks[i - 1].disc) && <li className="disc">CD {t.disc}</li>}
            <li>
              <Row className={t.id === status?.current?.id ? "current" : ""} onActivate={() => void play(book, i)}>
                <span className="n">{t.tracknum ?? i + 1}</span>
                <span className="main">
                  <div className="ti">{t.title}</div>
                  {begun(book) && i === book.track_index && <div className="su">Hier geht es bei {duration(book.position_s)} weiter</div>}
                </span>
                <span className="r">{duration(t.duration)}</span>
              </Row>
            </li>
          </Fragment>
        ))}
      </ul>
    </div>
  );
}
