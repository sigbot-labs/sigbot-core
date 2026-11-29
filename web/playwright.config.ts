import { defineConfig } from "@playwright/test";
const previewPort = Number(process.env.SIGBOT_WEB_TEST_PORT ?? "15174");
const previewUrl = `http://127.0.0.1:${previewPort}`;
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  fullyParallel: false,
  timeout: 30000,
  use: {
    baseURL: process.env.SIGBOT_WEB_URL ?? previewUrl,
    viewport: { width: 1440, height: 1100 },
    screenshot: "only-on-failure",
    ignoreHTTPSErrors: process.env.SIGBOT_WEB_TEST_INSECURE_TLS === "true",
    launchOptions: {
      executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
      args: process.env.SIGBOT_WEB_TEST_HOST
        ? [
            "--host-resolver-rules=MAP " +
              process.env.SIGBOT_WEB_TEST_HOST +
              " 127.0.0.1",
          ]
        : [],
    },
    trace: "retain-on-failure",
    ...(process.env.SIGBOT_PLAYWRIGHT_STORAGE_STATE
      ? { storageState: process.env.SIGBOT_PLAYWRIGHT_STORAGE_STATE }
      : {}),
  },
  webServer: process.env.SIGBOT_WEB_URL
    ? undefined
    : {
        command: `npm run preview -- --port ${previewPort} --strictPort`,
        url: previewUrl,
        reuseExistingServer: false,
        timeout: 30000,
      },
  reporter: [["list"], ["html", { open: "never" }]],
});
