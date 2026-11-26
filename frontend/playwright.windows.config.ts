import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './windows-tests',
  outputDir: './test-results-windows',
  forbidOnly: Boolean(process.env.CI),
  reporter: 'list',
  timeout: 120_000,
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:8765' },
});
