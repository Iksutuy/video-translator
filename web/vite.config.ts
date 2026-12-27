import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * Vite + Vitest configuration for the Pop Material SPA.
 *
 * - React + Tailwind v4 Vite plugins build the app.
 * - `/api` is proxied to the local FastAPI server (`vidtrans serve`, port 8080)
 *   during development; production is served same-origin from `web/dist`.
 * - Vitest uses jsdom with a shared setup file and only picks up `tests/`.
 */
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8080",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    clearMocks: true,
    restoreMocks: true,
    css: false,
  },
});
