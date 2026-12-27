import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ZoneProvider } from "./state";
import { watchForUpdates } from "./update";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ZoneProvider>
      <App />
    </ZoneProvider>
  </StrictMode>,
);

watchForUpdates();

// Service worker: only in production builds and secure contexts (https or localhost).
// On plain http://<NUC-IP> browsers refuse it – the app still works, it just can't be installed.
if (import.meta.env.PROD && "serviceWorker" in navigator && window.isSecureContext) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
