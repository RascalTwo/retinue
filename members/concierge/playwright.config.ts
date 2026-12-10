import { defineConfig, devices } from "@playwright/test";

// Journeys run the built page (vite preview) against fakes of switchboard, with Chromium's fake microphone.
export default defineConfig({
  testDir: "e2e",
  use: {
    ...devices["Pixel 7"],
    baseURL: "http://127.0.0.1:4179",
    trace: "retain-on-failure",
    launchOptions: {
      args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
    },
  },
  webServer: {
    command: "npx vite preview --host 127.0.0.1 --port 4179 --strictPort",
    url: "http://127.0.0.1:4179",
    reuseExistingServer: false,
  },
});
