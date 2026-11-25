import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './container-tests',
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: process.env.CONTAINER_URL ?? 'http://127.0.0.1:8080',
    ...devices['Desktop Chrome'],
  },
});
