// Settings for the unit and component tests (`npm test`). They run in jsdom, a simulated browser, so there is
// no real layout and no server; each test replaces `fetch` itself. Browser tests (Playwright) are left out.

import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    // Same "@/" import path as in tsconfig.json.
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    exclude: ["e2e/**", "node_modules/**", ".next/**"],
    // Styles are not needed in tests, so skip them.
    css: false,
    // Mocks are reset between tests, so one test can't affect the next.
    restoreMocks: true,
    clearMocks: true,
  },
});
