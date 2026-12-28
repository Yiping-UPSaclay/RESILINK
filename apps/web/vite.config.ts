import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run dev` serves the pages with live reload and passes the lab's calls to a running `resilink-web`.
const lab = { target: "http://127.0.0.1:8600", changeOrigin: true, headers: { origin: "http://127.0.0.1:8600" } };

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": lab, "/tiles": lab } },
  build: { chunkSizeWarningLimit: 2500 },
  test: { environment: "jsdom", include: ["src/**/*.test.ts"] },
});
