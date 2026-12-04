import { defineConfig, devices } from '@playwright/test';

const baseURL = process.env.LABSHELF_E2E_URL ?? 'http://127.0.0.1:3210';

export default defineConfig({
  testDir: './e2e',
  workers: 2,
  use: { ...devices['Desktop Chrome'], baseURL, trace: 'retain-on-failure' },
  webServer: process.env.CI && !process.env.LABSHELF_E2E_URL ? [
    {
      command: 'python -m uvicorn app.api:app --host 127.0.0.1 --port 8200',
      cwd: '../backend',
      url: 'http://127.0.0.1:8200/api/health',
      name: 'FastAPI',
    },
    {
      command: 'npm run start -- --hostname 127.0.0.1 --port 3210',
      url: baseURL,
      name: 'Next.js',
    },
  ] : undefined,
});
