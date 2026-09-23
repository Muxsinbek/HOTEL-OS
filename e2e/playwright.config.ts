import { defineConfig, devices } from "@playwright/test";

// Прогон идёт из контейнера Playwright в сети docker compose, поэтому адреса —
// service-имена. Снаружи (npx playwright test с хоста) сработают localhost-адреса.
export const WEB_URL = process.env.WEB_URL ?? "http://web:3000";
export const API_URL = process.env.API_URL ?? "http://api:8000";

export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  // Гостевые сессии, заявки и QR общие на весь стенд — параллель ломала бы изоляцию.
  workers: 1,
  fullyParallel: false,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: WEB_URL,
    // Телефон в руке, а не десктоп: размеры целей нажатия проверяются на нём же.
    ...devices["Pixel 7"],
    locale: "ru-RU",
    timezoneId: "Asia/Tashkent",
    trace: "retain-on-failure",
    video: "off",
  },
  projects: [{ name: "mobile-chromium" }],
});
