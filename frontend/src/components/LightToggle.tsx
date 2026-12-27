import { useState } from "react";

const KEY = "crate-light";

function isOff(): boolean {
  return document.documentElement.dataset.light === "off";
}

/** "light off" / "light on": a plain text switch between the white page and a black one.
 *  The choice is kept on this device; index.html applies it before the first paint. */
export function LightToggle() {
  const [off, setOff] = useState(isOff);
  const flip = () => {
    const next = !off;
    if (next) document.documentElement.dataset.light = "off";
    else delete document.documentElement.dataset.light;
    try {
      localStorage.setItem(KEY, next ? "off" : "on");
    } catch {
      /* private mode: the switch still works until the page is closed */
    }
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", next ? "#000000" : "#ffffff");
    setOff(next);
  };
  return (
    <button type="button" className="light-toggle" onClick={flip} aria-pressed={off}>
      {off ? "Helle Ansicht" : "Dunkle Ansicht"}
    </button>
  );
}
