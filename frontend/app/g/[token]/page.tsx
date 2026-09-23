// Точка входа с таблички в номере: {GUEST_APP_URL}/g/{token}.
// Страница ничего не рендерит для гостя, кроме «секунду» — её работа обменять токен
// на cookie и уйти на меню, не оставив токен в истории браузера.
import { ExchangeToken } from "@/app/g/[token]/ExchangeToken";
import { browserLocale, messagesFor } from "@/lib/guest-server";
import { I18nProvider } from "@/lib/i18n";

// Токен выпускается как 22 символа base64url; ограничение сверху — на случай ротации формата.
const TOKEN_RE = /^[A-Za-z0-9_-]{16,64}$/;

export default async function ScanPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const locale = await browserLocale();
  const { messages, fallback } = messagesFor(locale);

  return (
    <I18nProvider locale={locale} messages={messages} fallback={fallback}>
      <ExchangeToken token={token} valid={TOKEN_RE.test(token)} locale={locale} />
    </I18nProvider>
  );
}
