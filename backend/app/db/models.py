"""SQLAlchemy models for the metadata cache. See docs/DB_SCHEMA.md."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Artist(TimestampMixin, Base):
    __tablename__ = "artists"

    id: Mapped[int] = mapped_column(primary_key=True)
    mbid: Mapped[str | None] = mapped_column(String(36), unique=True)
    name: Mapped[str] = mapped_column(String(512), index=True)
    sort_name: Mapped[str | None] = mapped_column(String(512))
    disambiguation: Mapped[str | None] = mapped_column(String(512))
    lms_contributor_id: Mapped[int | None] = mapped_column(Integer, index=True)
    tidal_artist_id: Mapped[str | None] = mapped_column(String(64), index=True)
    wikidata_id: Mapped[str | None] = mapped_column(String(32))
    in_library: Mapped[bool] = mapped_column(Boolean, default=False)

    bios: Mapped[list[ArtistBio]] = relationship(back_populates="artist", cascade="all, delete-orphan")
    tags: Mapped[list[ArtistTag]] = relationship(back_populates="artist", cascade="all, delete-orphan")
    similar: Mapped[list[ArtistSimilar]] = relationship(
        back_populates="artist",
        cascade="all, delete-orphan",
        foreign_keys="ArtistSimilar.artist_id",
    )
    stats: Mapped[ArtistStats | None] = relationship(back_populates="artist", cascade="all, delete-orphan")


class Album(TimestampMixin, Base):
    __tablename__ = "albums"

    id: Mapped[int] = mapped_column(primary_key=True)
    # not unique: several LMS albums (e.g. split discs) may map to one release group
    mbid_release_group: Mapped[str | None] = mapped_column(String(36), index=True)
    mbid_release: Mapped[str | None] = mapped_column(String(36))
    title: Mapped[str] = mapped_column(String(512), index=True)
    artist_credit: Mapped[str] = mapped_column(String(1024))
    primary_type: Mapped[str | None] = mapped_column(String(32))
    first_release_year: Mapped[int | None] = mapped_column(Integer)
    label: Mapped[str | None] = mapped_column(String(256))
    catalog_number: Mapped[str | None] = mapped_column(String(128))
    lms_album_id: Mapped[int | None] = mapped_column(Integer, index=True)
    tidal_album_id: Mapped[str | None] = mapped_column(String(64), index=True)
    in_library: Mapped[bool] = mapped_column(Boolean, default=False)

    artists: Mapped[list[AlbumArtist]] = relationship(back_populates="album", cascade="all, delete-orphan")
    reviews: Mapped[list[Review]] = relationship(back_populates="album", cascade="all, delete-orphan")
    credits: Mapped[list[Credit]] = relationship(back_populates="album", cascade="all, delete-orphan")
    places: Mapped[list[AlbumPlace]] = relationship(back_populates="album", cascade="all, delete-orphan")


class AlbumArtist(Base):
    __tablename__ = "album_artists"

    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    join_phrase: Mapped[str | None] = mapped_column(String(64))

    album: Mapped[Album] = relationship(back_populates="artists")
    artist: Mapped[Artist] = relationship()


class ArtistBio(Base):
    __tablename__ = "artist_bios"
    __table_args__ = (UniqueConstraint("artist_id", "source", "lang"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    lang: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str] = mapped_column(Text)
    content_html: Mapped[str | None] = mapped_column(Text)
    paragraphs: Mapped[str | None] = mapped_column(Text)  # JSON: lead section with artist links
    image_url: Mapped[str | None] = mapped_column(String(1024))  # Wikimedia Commons, or LMS path (source tidal)
    image_page: Mapped[str | None] = mapped_column(String(1024))
    source_url: Mapped[str] = mapped_column(String(1024))
    license: Mapped[str | None] = mapped_column(String(128))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    artist: Mapped[Artist] = relationship(back_populates="bios")


class PlayHistory(Base):
    """What was played, newest first on the home page (LMS keeps no usable history for streams)."""

    __tablename__ = "play_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    player_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str | None] = mapped_column(String(512))
    artist: Mapped[str | None] = mapped_column(String(512))
    album: Mapped[str | None] = mapped_column(String(512))
    album_id: Mapped[int | None] = mapped_column(ForeignKey("albums.id", ondelete="SET NULL"))
    lms_album_id: Mapped[int | None] = mapped_column(Integer)
    coverid: Mapped[str | None] = mapped_column(String(64))
    artwork_url: Mapped[str | None] = mapped_column(String(1024))
    remote: Mapped[bool] = mapped_column(Boolean, default=False)
    url: Mapped[str | None] = mapped_column(String(2048))  # tidal://…, a podcast episode, a radio stream


class NewRelease(Base):
    """Recent / upcoming release groups by artists in the library (MusicBrainz)."""

    __tablename__ = "new_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    release_group_mbid: Mapped[str] = mapped_column(String(36), unique=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(512))
    artist_credit: Mapped[str] = mapped_column(String(1024))
    release_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY, YYYY-MM or YYYY-MM-DD
    primary_type: Mapped[str | None] = mapped_column(String(32))
    secondary_types: Mapped[str] = mapped_column(String(256), default="")
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ArtistTag(Base):
    __tablename__ = "artist_tags"
    __table_args__ = (UniqueConstraint("artist_id", "tag", "source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
    tag: Mapped[str] = mapped_column(String(128), index=True)
    weight: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32))

    artist: Mapped[Artist] = relationship(back_populates="tags")


class ArtistSimilar(Base):
    __tablename__ = "artist_similar"
    __table_args__ = (UniqueConstraint("artist_id", "similar_name", "source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
    similar_name: Mapped[str] = mapped_column(String(512))
    similar_mbid: Mapped[str | None] = mapped_column(String(36))
    similar_artist_id: Mapped[int | None] = mapped_column(ForeignKey("artists.id", ondelete="SET NULL"))
    match: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32))

    artist: Mapped[Artist] = relationship(back_populates="similar", foreign_keys=[artist_id])
    similar_artist: Mapped[Artist | None] = relationship(foreign_keys=[similar_artist_id])


class ArtistStats(Base):
    __tablename__ = "artist_stats"

    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True)
    listeners: Mapped[int | None] = mapped_column(Integer)
    playcount: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(32))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    artist: Mapped[Artist] = relationship(back_populates="stats")


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("album_id", "source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(32))
    url: Mapped[str] = mapped_column(String(1024))
    headline: Mapped[str | None] = mapped_column(String(1024))
    author: Mapped[str | None] = mapped_column(String(256))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score: Mapped[float | None] = mapped_column(Float)
    score_max: Mapped[float | None] = mapped_column(Float)
    score_normalized: Mapped[int | None] = mapped_column(Integer)
    accolade: Mapped[str | None] = mapped_column(String(128))
    excerpt: Mapped[str | None] = mapped_column(Text)
    match_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    ratings: Mapped[list | None] = mapped_column(JSON)  # Wikipedia ratings box
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    album: Mapped[Album] = relationship(back_populates="reviews")


class Credit(Base):
    __tablename__ = "credits"
    __table_args__ = (
        UniqueConstraint("album_id", "artist_id", "role", "role_detail", "recording_mbid"),
        Index("ix_credits_artist_role", "artist_id", "role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), index=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(64))
    role_detail: Mapped[str | None] = mapped_column(String(256))
    scope: Mapped[str] = mapped_column(String(16), default="release")
    recording_mbid: Mapped[str | None] = mapped_column(String(36))
    recording_title: Mapped[str | None] = mapped_column(String(512))
    disc_number: Mapped[int | None] = mapped_column(Integer)
    track_number: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(32), default="musicbrainz")

    album: Mapped[Album] = relationship(back_populates="credits")
    artist: Mapped[Artist] = relationship()


class ArtistAppearance(Base):
    """Everything a person contributed to according to MusicBrainz (beyond the own library).

    One row per (artist, release group); roles is JSON: {"instrument": ["bass guitar"], "producer": []}."""

    __tablename__ = "artist_appearances"
    __table_args__ = (UniqueConstraint("artist_id", "release_group_mbid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"), index=True)
    release_group_mbid: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(512))
    artist_credit: Mapped[str] = mapped_column(String(1024))
    year: Mapped[int | None] = mapped_column(Integer)
    primary_type: Mapped[str | None] = mapped_column(String(32))
    secondary_types: Mapped[str] = mapped_column(String(256), default="")  # comma separated
    roles: Mapped[str] = mapped_column(Text, default="{}")
    track_count: Mapped[int] = mapped_column(Integer, default=0)
    release_wide: Mapped[bool] = mapped_column(Boolean, default=False)


class AlbumPlace(Base):
    __tablename__ = "album_places"

    id: Mapped[int] = mapped_column(primary_key=True)
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), index=True)
    place_name: Mapped[str] = mapped_column(String(512))
    place_mbid: Mapped[str | None] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(String(64))
    begin_date: Mapped[str | None] = mapped_column(String(10))  # MB partial dates: "1959", "1959-03"
    end_date: Mapped[str | None] = mapped_column(String(10))

    album: Mapped[Album] = relationship(back_populates="places")


class ZoneSettings(Base):
    """Per-player behaviour owned by this app (not by LMS)."""

    __tablename__ = "zone_settings"

    player_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    volume_mode: Mapped[str] = mapped_column(String(16), default="variable")  # variable | fixed
    fixed_volume: Mapped[int] = mapped_column(Integer, default=100)
    max_volume: Mapped[int | None] = mapped_column(Integer)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # not in the zone list
    icon: Mapped[str | None] = mapped_column(String(20), nullable=True)  # zone symbol in the app
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppState(Base):
    """Small key/value store (e.g. last seen LMS scan timestamp)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class FetchState(Base):
    __tablename__ = "fetch_state"
    __table_args__ = (UniqueConstraint("provider", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    entity_type: Mapped[str] = mapped_column(String(16))
    entity_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # ok | not_found | error | rate_limited
    http_status: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(String(256))
    last_modified: Mapped[str | None] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PodcastFeed(Base):
    """A subscribed podcast (RSS feed), checked for new episodes in the background."""

    __tablename__ = "podcast_feeds"

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_url: Mapped[str] = mapped_column(String(2048), unique=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    author: Mapped[str | None] = mapped_column(String(512))
    description: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(String(2048))
    link: Mapped[str | None] = mapped_column(String(2048))
    subscribed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(512))
    etag: Mapped[str | None] = mapped_column(String(256))
    last_modified: Mapped[str | None] = mapped_column(String(64))
    categories: Mapped[str | None] = mapped_column(Text)  # JSON list of the feed's own categories

    episodes: Mapped[list[PodcastEpisode]] = relationship(back_populates="feed", cascade="all, delete-orphan")


class PodcastEpisode(Base):
    """One episode of a feed, with what the listener did with it (position, played, saved for later)."""

    __tablename__ = "podcast_episodes"
    __table_args__ = (UniqueConstraint("feed_id", "guid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_id: Mapped[int] = mapped_column(ForeignKey("podcast_feeds.id", ondelete="CASCADE"), index=True)
    guid: Mapped[str] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(String(1024), default="")
    description: Mapped[str | None] = mapped_column(Text)
    published: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    duration_s: Mapped[int | None] = mapped_column(Integer)
    audio_url: Mapped[str] = mapped_column(String(2048), index=True)
    mime: Mapped[str | None] = mapped_column(String(64))
    image_url: Mapped[str | None] = mapped_column(String(2048))
    position_s: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    played: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    listened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last time it was playing
    later_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # on "Später hören" since
    chapters: Mapped[str | None] = mapped_column(Text)  # JSON [[second, title], …]
    chapters_url: Mapped[str | None] = mapped_column(String(2048))  # the feed's chapter file, read when first asked for
    # saved_file, saved_bytes, saved_at of migration 0011 are left over and unused

    feed: Mapped[PodcastFeed] = relationship(back_populates="episodes")


class PodcastHiddenRec(Base):
    """A recommended podcast the listener does not want to see again."""

    __tablename__ = "podcast_hidden_recs"

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_url: Mapped[str] = mapped_column(String(2048), unique=True)
    hidden_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class Playlist(Base):
    """A playlist of the user's own, kept by audiobank (Lyrion has no playlist folder set):
    library files and streamed titles mixed, played through Lyrion's queue."""

    __tablename__ = "playlists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list[PlaylistItem]] = relationship(
        back_populates="playlist", cascade="all, delete-orphan", order_by="PlaylistItem.position"
    )


class PlaylistItem(Base):
    __tablename__ = "playlist_items"
    __table_args__ = (Index("ix_playlist_items_playlist_position", "playlist_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    playlist_id: Mapped[int] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    # what Lyrion plays: a library track by id (ids survive a "scan for changes"), else the url
    url: Mapped[str] = mapped_column(String(2048))
    lms_track_id: Mapped[int | None] = mapped_column(Integer)
    lms_album_id: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(512))
    artist: Mapped[str | None] = mapped_column(String(512))
    album: Mapped[str | None] = mapped_column(String(512))
    image: Mapped[str | None] = mapped_column(String(2048))  # an /api/… or /imageproxy/… path, never a third-party url
    duration: Mapped[float | None] = mapped_column(Float)

    playlist: Mapped[Playlist] = relationship(back_populates="items")

class AudiobookMark(Base):
    """The listener's own word on whether an album is an audiobook; without one its genre decides.
    Kept by artist and title, because Lyrion's album ids change with a full rescan."""

    __tablename__ = "audiobook_marks"

    album_key: Mapped[str] = mapped_column(String(1600), primary_key=True)
    title: Mapped[str] = mapped_column(String(512))  # as Lyrion spells it, to find the album again
    is_book: Mapped[bool] = mapped_column(Boolean)
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AudiobookPlace(Base):
    """Where an audiobook was left, in whatever room that was."""

    __tablename__ = "audiobook_places"

    book_key: Mapped[str] = mapped_column(String(1600), primary_key=True)
    track_url: Mapped[str] = mapped_column(String(2048))
    track_index: Mapped[int] = mapped_column(Integer)  # in the whole book, if the file has moved
    position_s: Mapped[int] = mapped_column(Integer)
    finished: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    listened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Favorite(Base):
    """A heart: an album or a title the listener likes best, for files and streamed copies alike.
    Kept by artist and title, because Lyrion's ids change with a full rescan."""

    __tablename__ = "favorites"

    key: Mapped[str] = mapped_column(String(1600), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # album | title
    artist: Mapped[str] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(String(512))
    album: Mapped[str | None] = mapped_column(String(512))  # of a title
    url: Mapped[str | None] = mapped_column(String(2048))  # what Lyrion plays for a title
    href: Mapped[str | None] = mapped_column(String(1600))  # page of an album that is not in the library
    image: Mapped[str | None] = mapped_column(String(2048))  # "cover:<id>" or an /imageproxy/… or /api/… path
    duration: Mapped[float | None] = mapped_column(Float)
    tracks: Mapped[list | None] = mapped_column(JSON)  # addresses of the titles of a streamed album
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
