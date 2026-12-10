import { defineConfig, devices } from "@playwright/test";

// Journeys run the built page (vite preview) on a Pixel-sized screen, with the server's answers faked by page.route.
export default defineConfig({
  testDir: "e2e",
  use: {
    ...devices["Pixel 7"],
    baseURL: "http://127.0.0.1:4180",
    trace: "retain-on-failure",
    // Chromium's fake camera, allowed without asking: the scanner needs a picture to look at.
    launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
  },
  webServer: {
    command: "npx vite preview --host 127.0.0.1 --port 4180 --strictPort",
    url: "http://127.0.0.1:4180",
    reuseExistingServer: false,
  },
});
