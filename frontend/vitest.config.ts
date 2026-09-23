import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// Тесты рендерера формы — чистые функции, DOM не нужен: планировщик отделён от
// разметки как раз для того, чтобы правила проверялись без браузера.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL(".", import.meta.url)) },
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
  },
});
