import { defineConfig, devices } from '@playwright/test';
import base from './playwright.config';

const chromium = base.projects?.find(
  project => project.name === 'chromium'
);

if (!chromium) {
  throw new Error('Chromium project configuration not found');
}

export default defineConfig({
  ...base,
  workers: 1,
  fullyParallel: false,
  projects: [
    chromium,
    {
      ...chromium,
      name: 'firefox',
      use: {
        ...chromium.use,
        ...devices['Desktop Firefox'],
        browserName: 'firefox',
        channel: undefined,
      },
    },
    {
      ...chromium,
      name: 'webkit',
      use: {
        ...chromium.use,
        ...devices['Desktop Safari'],
        browserName: 'webkit',
        channel: undefined,
      },
    },
  ],
});
