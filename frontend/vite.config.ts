import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

declare const process: { env: Record<string, string | undefined> }; // avoids @types/node just for this

// Dev: `npm run dev` on :5173, API calls are proxied to the backend.
// Prod: `npm run build` -> dist/, served by the FastAPI backend under "/".
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      "/api": { target: process.env.BACKEND_URL ?? "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 600 },
});
