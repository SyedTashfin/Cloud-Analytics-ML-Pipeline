import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir:'./tests',
  use:{baseURL:'http://127.0.0.1:4176',browserName:'chromium',...(process.env.METRIC_CHROME_CHANNEL ? {channel:process.env.METRIC_CHROME_CHANNEL}:{}), viewport:{width:1586,height:992}},
  webServer:{command:'npm run preview -- --port 4176',url:'http://127.0.0.1:4176',reuseExistingServer:!process.env.CI},
  reporter:'list',
});
