import { expect, request, test, type Page } from "@playwright/test";

import { freshToken, lastRoom, Staff, type Room } from "./fixtures";
import { API_URL, WEB_URL } from "../playwright.config";

const SLUG = process.env.SEED_HOTEL_SLUG ?? "demo";
const RECEPTION = process.env.SEED_RECEPTION_EMAIL ?? "reception@demo.hotelos.uz";
const PASSWORD = process.env.SEED_STAFF_PASSWORD ?? "demo-password-2026";
const BOARD = `/${SLUG}/app/requests`;

// Вход один раз на файл: защита от перебора (Phase 3) справедливо тормозит шесть
// подряд идущих логинов одного аккаунта, и тесты начинают падать на ровном месте.
const AUTH = "/tmp/reception-auth.json";

let admin: Staff;
let room: Room;

test.beforeAll(async () => {
  admin = await Staff.admin();
  room = await lastRoom(admin);

  const reception = await request.newContext({ baseURL: WEB_URL });
  const response = await reception.post("/api/v1/auth/login", {
    data: { hotel_slug: SLUG, email: RECEPTION, password: PASSWORD },
  });
  expect(response.ok(), await response.text()).toBe(true);
  await reception.storageState({ path: AUTH });
  await reception.dispose();
});

test.afterAll(async () => {
  await admin.dispose();
});

/** Заявка гостя через API: дашборд должен узнать о ней сам, из потока событий. */
async function guestOrdersTaxi(destination: string): Promise<void> {
  const token = await freshToken(admin, room);
  const { request } = await import("@playwright/test");
  const guest = await request.newContext({ baseURL: API_URL });
  const session = await guest.post("/api/v1/guest/sessions", { data: { token } });
  expect(session.ok()).toBe(true);
  const csrf = (await guest.storageState()).cookies.find((c) => c.name === "hg_csrf")?.value ?? "";
  const created = await guest.post("/api/v1/guest/requests", {
    headers: { "X-CSRF-Token": csrf, "Idempotency-Key": `e2e-${Date.now()}` },
    data: { service_code: "taxi", payload: { destination, passengers: 2 } },
  });
  expect(created.ok(), await created.text()).toBe(true);
  await guest.dispose();
}

/** Вход через форму — проверяется отдельным тестом, остальные приходят с сессией. */
async function login(page: Page): Promise<void> {
  await page.goto(`/${SLUG}/login`);
  await page.getByLabel("Email").fill(RECEPTION);
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.waitForURL(`**/${SLUG}/app**`);
}

/** Колонка доски по её маркеру: внешняя секция тоже содержит заголовки колонок. */
function column(page: Page, id: "new" | "in_work" | "closed_today") {
  return page.locator(`[data-column="${id}"]`);
}

test.describe("вход через форму", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("логин → заявка приезжает в колонку → принять → выполнено", async ({ page }) => {
    await login(page);
    await page.goto(BOARD);
    await expect(page.getByRole("heading", { name: "Заявки" })).toBeVisible();
    await expect(page.getByText("живая лента")).toBeVisible();

    const destination = `Чорсу ${Date.now()}`;
    await guestOrdersTaxi(destination);

    // Без перезагрузки: карточка приехала потоком событий.
    const card = page.locator("article", { hasText: destination });
    await expect(card).toBeVisible();
    await expect(column(page, "new").locator("article", { hasText: destination })).toBeVisible();

    await card.getByRole("button", { name: "Принять" }).click();
    await expect(
      column(page, "in_work").locator("article", { hasText: destination }),
    ).toBeVisible();

    await card.getByRole("button", { name: "Выполнено" }).click();
    await expect(
      column(page, "closed_today").locator("article", { hasText: destination }),
    ).toBeVisible();
    await expect(
      column(page, "new").locator("article", { hasText: destination }),
    ).toHaveCount(0);
  });
});

test.use({ storageState: AUTH });

test("фильтр по номеру комнаты", async ({ page }) => {
  await page.goto(BOARD);
  const destination = `Аэропорт ${Date.now()}`;
  await guestOrdersTaxi(destination);
  await expect(page.locator("article", { hasText: destination })).toBeVisible();

  await page.getByLabel("Фильтр по номеру комнаты").fill(room.number);
  await expect(page.locator("article", { hasText: destination })).toBeVisible();

  await page.getByLabel("Фильтр по номеру комнаты").fill("нет-такого");
  await expect(page.locator("article", { hasText: destination })).toHaveCount(0);
  await expect(page.getByText("Пусто — всё разобрано").first()).toBeVisible();
});

test("пустая колонка успокаивает, а не выглядит сбоем", async ({ page }) => {
  await page.goto(BOARD);
  await page.getByLabel("Фильтр по номеру комнаты").fill("заведомо-пусто");

  await expect(page.getByText("Пусто — всё разобрано")).toBeVisible();
  await expect(page.getByText("Никто ничего не ждёт")).toBeVisible();
  await expect(page.getByText(/ошибк|error/i)).toHaveCount(0);
});

test("переключатель звука переживает перезагрузку", async ({ page }) => {
  await page.goto(BOARD);

  const toggle = page.getByRole("button", { name: /Звук/ });
  await expect(toggle).toHaveText(/Звук включён/);
  await toggle.click();
  await expect(toggle).toHaveText(/Звук выключен/);

  await page.reload();
  await expect(page.getByRole("button", { name: /Звук/ })).toHaveText(/Звук выключен/);

  // Настройка рабочего места — единственное, что лежит в localStorage.
  const stored = await page.evaluate(() => ({ ...localStorage }));
  expect(Object.keys(stored)).toEqual(["hotelos.dashboard.sound"]);
});

test("история открывается и фильтруется", async ({ page }) => {
  await page.goto(BOARD);
  await page.getByRole("link", { name: "История" }).click();

  await expect(page.getByRole("heading", { name: "История заявок" })).toBeVisible();
  await page.getByLabel("Фильтр по номеру комнаты").fill("заведомо-пусто");
  await expect(page.getByText("Заявок с такими условиями нет")).toBeVisible();
});

test("цели нажатия на доске не меньше 44 px", async ({ page }) => {
  await page.goto(BOARD);
  await guestOrdersTaxi(`Цели ${Date.now()}`);

  const accept = page.getByRole("button", { name: "Принять" }).first();
  await expect(accept).toBeVisible();
  const box = await accept.boundingBox();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
});
