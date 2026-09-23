import { expect, test, type Page } from "@playwright/test";

import { freshToken, lastRoom, revokeToken, setStatus, Staff, type Room } from "./fixtures";

let admin: Staff;
let reception: Staff;
let room: Room;

test.beforeAll(async () => {
  admin = await Staff.admin();
  reception = await Staff.reception();
  room = await lastRoom(admin);
});

test.afterAll(async () => {
  await admin.dispose();
  await reception.dispose();
});

/** Скан таблички: /g/{token} → меню. Возвращает страницу, уже готовую к заказу. */
async function scan(page: Page): Promise<void> {
  const token = await freshToken(admin, room);
  await page.goto(`/g/${token}`);
  await page.waitForURL("**/g");
  await expect(page.getByRole("heading", { name: "Чем помочь?" })).toBeVisible();
}

async function orderTaxi(page: Page, destination: string): Promise<string> {
  await page.getByRole("link", { name: /Такси/ }).click();
  await page.getByRole("textbox").first().fill(destination);
  await page.getByRole("button", { name: "Отправить заявку" }).click();
  await page.waitForURL(/\/g\/requests\/[0-9a-f-]{36}$/);
  return page.url().split("/").pop() as string;
}

test("скан → меню → форма → отправка → статус по SSE", async ({ page }) => {
  await scan(page);

  // Токен не остался ни в адресе, ни в истории: назад — к пустой странице, а не к QR.
  expect(page.url()).toMatch(/\/g$/);

  await orderTaxi(page, "Чорсу базар");
  await expect(page.getByRole("status")).toHaveText("Отправлена");
  await expect(page.getByText("Ресепшен видит вашу заявку")).toBeVisible();

  const requestId = page.url().split("/").pop() as string;
  await setStatus(reception, requestId, "accepted");
  // Без перезагрузки: статус приезжает потоком событий.
  await expect(page.getByRole("status")).toHaveText("Принята");
  await expect(page.getByText("Ресепшен взял заявку")).toBeVisible();

  await setStatus(reception, requestId, "done");
  await expect(page.getByRole("status")).toHaveText("Выполнена");

  // Закрытую заявку можно оценить одним нажатием.
  await page.getByRole("button", { name: /Да, спасибо/ }).click();
  await expect(page.getByText("ресепшен это увидит")).toBeVisible();
  await page.reload();
  await expect(page.getByText("ресепшен это увидит")).toBeVisible();
});

test("отмена, пока заявка не принята", async ({ page }) => {
  await scan(page);
  await orderTaxi(page, "Аэропорт");

  await page.getByRole("button", { name: "Отменить заявку" }).click();
  await page.getByRole("button", { name: "Отменить заявку" }).click(); // подтверждение
  await expect(page.getByRole("status")).toHaveText("Отменена");

  await page.goto("/g/requests");
  await expect(page.getByRole("listitem").getByText("Отменена")).toBeVisible();
});

test("язык сохраняется после перезагрузки", async ({ page }) => {
  await scan(page);

  await page.getByRole("button", { name: "EN" }).click();
  await expect(page.getByRole("heading", { name: "How can we help?" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("heading", { name: "How can we help?" })).toBeVisible();

  // Язык живёт в сессии на сервере, а не в localStorage.
  const stored = await page.evaluate(() => ({
    local: { ...localStorage },
    session: { ...sessionStorage },
  }));
  expect(stored).toEqual({ local: {}, session: {} });

  await page.getByRole("button", { name: "RU" }).click();
  await expect(page.getByRole("heading", { name: "Чем помочь?" })).toBeVisible();
});

test("отозванный QR ведёт на ресепшен", async ({ page }) => {
  const token = await freshToken(admin, room);
  await revokeToken(admin, room);

  await page.goto(`/g/${token}`);
  await expect(page.getByRole("heading", { name: "Обратитесь на ресепшен" })).toBeVisible();
  await expect(page.getByText("QR-код больше не действует")).toBeVisible();
});

test("оборванная отправка и повтор создают одну заявку", async ({ page }) => {
  await scan(page);
  await page.getByRole("link", { name: /Такси/ }).click();
  await page.getByRole("textbox").first().fill("Ташкент Сити");

  // Сеть отваливается ПОСЛЕ того, как сервер принял заявку: клиент видит обрыв,
  // заявка уже создана. Повтор с тем же Idempotency-Key не должен создать вторую.
  await page.route("**/api/v1/guest/requests", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await route.fetch();
    await route.abort("failed");
  });
  await page.getByRole("button", { name: "Отправить заявку" }).click();
  await expect(page.getByText("Нет связи")).toBeVisible();

  await page.unroute("**/api/v1/guest/requests");
  await page.getByRole("button", { name: "Повторить" }).click();
  await page.waitForURL(/\/g\/requests\/[0-9a-f-]{36}$/);

  await page.goto("/g/requests");
  await expect(page.getByText("Ташкент Сити")).toHaveCount(0); // текст заявки не в списке
  await expect(page.locator("li")).toHaveCount(1);
});

test("пустой список зовёт к действию, а не сообщает «нет данных»", async ({ page }) => {
  await scan(page);
  await page.getByRole("link", { name: "Мои заявки" }).click();

  await expect(page.getByText("Вы ещё ничего не заказывали")).toBeVisible();
  await page.getByRole("link", { name: "Выбрать услугу" }).click();
  await expect(page.getByRole("heading", { name: "Чем помочь?" })).toBeVisible();
});

test("цели нажатия не меньше 56 px", async ({ page }) => {
  await scan(page);
  const card = page.getByRole("link", { name: /Такси/ });
  const box = await card.boundingBox();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(56);

  await card.click();
  const chip = page.getByRole("radio").first();
  const chipBox = await chip.boundingBox();
  expect(chipBox?.height ?? 0).toBeGreaterThanOrEqual(56);
});
