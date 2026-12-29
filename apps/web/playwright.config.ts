import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// The real pages on a real server, over the synthetic territory in a data folder of its own (never ./data).
const data = (process.env.RESILINK_E2E_DATA ??= mkdtempSync(join(tmpdir(), "resilink-e2e-")));
const port = 8611;

export default defineConfig({
  testDir: "e2e",
  timeout: process.env.CI ? 90_000 : 40_000,
  expect: { timeout: 10_000 }, // in CI, maps are drawn by the processor, three at a time
  fullyParallel: true,
  workers: process.env.CI ? 3 : 4,
  reporter: "line",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1500, height: 900 },
    channel: process.env.CI ? undefined : "chrome", // CI installs Playwright's own; a person's computer has Chrome
    // CI has no graphics card: its processor draws the maps, slowly. A person's computer draws them as its browser does.
    launchOptions: { args: process.env.CI ? ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] : [] },
    screenshot: "only-on-failure",
  },
  webServer: {
    // a small run and a small study first, so there are results to show and plans to compare
    command: `uv run --no-sync python apps/web/e2e/prepare.py && uv run --no-sync resilink-web --no-browser --port ${port}`,
    cwd: "../..",
    url: `http://127.0.0.1:${port}/api/v1/session`,
    timeout: 120_000,
    env: { RESILINK_DATA: data, RESILINK_AI: "off", RESILINK_DOTENV: "off" },
  },
});
