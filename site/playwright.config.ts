import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  fullyParallel: true,
  timeout: 45_000,
  use: {
    headless: true,
    baseURL: 'http://127.0.0.1:4321/token-plan-monitor/',
    viewport: { width: 1440, height: 1000 },
    launchOptions: { channel: process.env.PLAYWRIGHT_CHROMIUM_CHANNEL },
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'npm run build && npm run preview -- --host 127.0.0.1 --port 4321 --ignore-lock',
    url: 'http://127.0.0.1:4321/token-plan-monitor/',
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
