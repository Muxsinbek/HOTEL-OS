// Бюджет первого экрана: «меню услуг < 1.5 с на 3G Slow».
// Запуск: make perf. Меряется production-сборка — dev-бандл к делу отношения не имеет.
import { chromium, devices, request } from "@playwright/test";

const API = "http://api:8000";
const WEB = process.env.WEB_URL ?? "http://web-e2e:3000";

// DevTools «Slow 3G»: 400 кбит/с вниз, 400 кбит/с вверх, 400 мс RTT.
const SLOW_3G = {
  offline: false,
  downloadThroughput: (400 * 1024) / 8,
  uploadThroughput: (400 * 1024) / 8,
  latency: 400,
};

const admin = await request.newContext({ baseURL: API });
await admin.post("/api/v1/auth/login", {
  data: { hotel_slug: "demo", email: "admin@demo.hotelos.uz", password: "demo-password-2026" },
});
const csrf = (await admin.storageState()).cookies.find((c) => c.name === "csrf_token").value;
const rooms = await (await admin.get("/api/v1/admin/rooms")).json();
const room = rooms[rooms.length - 1];
const { token } = await (
  await admin.post(`/api/v1/admin/rooms/${room.id}/token`, { headers: { "X-CSRF-Token": csrf } })
).json();

const browser = await chromium.launch();
const context = await browser.newContext({ ...devices["Pixel 7"], baseURL: WEB, locale: "ru-RU" });
const page = await context.newPage();

// Сессия уже есть: меряем экран меню, а не обмен токена. Ждём именно меню —
// адрес становится /g раньше, чем появляется cookie сессии.
await page.goto(`/g/${token}`);
await page.getByRole("heading", { name: "Чем помочь?" }).waitFor();

const client = await context.newCDPSession(page);
await client.send("Network.enable");
await client.send("Network.emulateNetworkConditions", SLOW_3G);
await client.send("Network.setCacheDisabled", { cacheDisabled: true });

const started = Date.now();
await page.goto("/g", { waitUntil: "commit" });
await page.getByRole("heading", { name: "Чем помочь?" }).waitFor({ timeout: 60_000 });
const visible = Date.now() - started;

// Полная загрузка (с JS) — отдельно от «экран виден»: гость читает меню раньше,
// чем догружается интерактив.
await page.waitForLoadState("load");
const interactive = Date.now() - started;

const paint = await page.evaluate(() =>
  performance.getEntriesByType("paint").map((entry) => [entry.name, Math.round(entry.startTime)]),
);
const transferred = await page.evaluate(() =>
  performance
    .getEntriesByType("resource")
    .reduce((sum, entry) => sum + (entry.transferSize || entry.encodedBodySize || 0), 0),
);
const document_ = await page.evaluate(
  () => performance.getEntriesByType("navigation")[0]?.transferSize ?? 0,
);

console.log("3G Slow: меню видно через", visible, "мс; загрузка целиком", interactive, "мс");
console.log("paint:", JSON.stringify(paint));
console.log(
  "передано:",
  Math.round((transferred + document_) / 1024),
  "КиБ (HTML",
  Math.round(document_ / 1024),
  "КиБ)",
);

await browser.close();
await admin.dispose();
