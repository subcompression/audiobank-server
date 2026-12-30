// Runs inside the audiobank page and tells the Android app what it cannot see from outside: the selected
// speaker, this phone's player id, whether offline music plays, and the colour behind the status bar.
// It relies on the names used in frontend/src: localStorage "linernotes.zone" (state.tsx),
// "linernotes.phone.id" / ".name" / ".on" (phone.ts), "crate-light" (LightToggle.tsx), and blob: addresses
// for offline music (offline/player.ts). The page itself needs no change for the app.
(function (carry) {
  "use strict";
  if (window.__audiobankApp) return;
  const app = window.AudiobankApp;
  if (!app) return;
  const KEYS = ["linernotes.zone", "linernotes.phone.id", "linernotes.phone.name", "linernotes.phone.on", "crate-light"];
  const say = (what) => app.post(JSON.stringify(what));

  // The page keeps its settings per address. When the app switches between home and away, they come along.
  let changed = false;
  for (const key of carry ? KEYS : []) {
    const value = carry[key] ?? null;
    if (localStorage.getItem(key) === value) continue;
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
    changed = true;
  }
  window.__audiobankApp = {};
  if (changed) {
    app.carried();
    location.reload();
    return;
  }

  const own = app.phoneId?.();
  if (own && !localStorage.getItem("linernotes.phone.id")) localStorage.setItem("linernotes.phone.id", own);

  const tell = () => say({ settings: Object.fromEntries(KEYS.map((k) => [k, localStorage.getItem(k)])) });
  const setItem = Storage.prototype.setItem;
  Storage.prototype.setItem = function (key, value) {
    setItem.call(this, key, value);
    if (this === localStorage && KEYS.includes(key)) tell();
  };
  const removeItem = Storage.prototype.removeItem;
  Storage.prototype.removeItem = function (key) {
    removeItem.call(this, key);
    if (this === localStorage && KEYS.includes(key)) tell();
  };
  tell();

  // Android's WebView has no Media Session API: this one passes titles and buttons on to the app.
  const handlers = {};
  if (!("mediaSession" in navigator)) {
    let metadata = null;
    window.MediaMetadata = class { constructor(init) { Object.assign(this, init); } };
    Object.defineProperty(navigator, "mediaSession", {
      value: {
        playbackState: "none",
        get metadata() { return metadata; },
        set metadata(m) { metadata = m; offline(); },
        setActionHandler(action, fn) { handlers[action] = fn; },
        setPositionState() {},
      },
    });
  }

  let playing = null; // the <audio> element with offline music
  let last = "";
  function offline() {
    const m = navigator.mediaSession.metadata;
    const now = { playing: !!playing, title: m?.title ?? "", artist: m?.artist ?? "", album: m?.album ?? "" };
    if (!now.playing) now.title = now.artist = now.album = ""; // titles of the server's music are not ours to tell
    const text = JSON.stringify(now);
    if (text !== last) { last = text; say({ offline: now }); }
  }
  // In the car the app itself is this phone's player. The page's own one then only pretends to play: to
  // phone.ts everything looks as usual, and there is no second connection that would take the music away.
  const fromServer = (el) => el.src.includes("/api/phone/");
  let phone = null; // the <audio> element of phone.ts
  let pretends = false;
  window.__audiobankApp.hold = (on) => {
    if (!phone) return;
    if (on) phone.pause();
    else if (pretends) phone.dispatchEvent(new Event("error")); // connects again, now with sound
    if (!on) pretends = false;
  };

  const known = new WeakSet();
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    if (fromServer(this)) {
      phone = this;
      if (app.streams?.()) {
        pretends = true;
        setTimeout(() => this.dispatchEvent(new Event("playing")));
        return Promise.resolve();
      }
    }
    if (!known.has(this)) {
      known.add(this);
      const update = () => {
        const mine = !this.paused && !this.ended && this.src.startsWith("blob:");
        if (mine) playing = this;
        else if (playing === this) playing = null;
        offline();
      };
      for (const ev of ["play", "playing", "pause", "ended", "emptied"]) this.addEventListener(ev, update);
    }
    return play.call(this);
  };

  window.__audiobankApp.action = (name) => handlers[name]?.({ action: name });

  const meta = document.querySelector('meta[name="theme-color"]');
  const colour = () => say({ colour: meta.getAttribute("content") });
  if (meta) {
    new MutationObserver(colour).observe(meta, { attributes: true, attributeFilter: ["content"] });
    colour();
  }
})(__CARRY__);
