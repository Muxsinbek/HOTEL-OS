import { requireStaff } from "@/lib/api-server";

import LogoutButton from "../app/LogoutButton";
import PasswordForm from "./PasswordForm";

export const dynamic = "force-dynamic";

// Вне /app: layout кабинета отправляет сюда сотрудника с временным паролем,
// и если бы страница была внутри, редирект шёл бы по кругу.
export default async function PasswordPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const me = await requireStaff(slug, { allowPendingPassword: true });
  const forced = me.staff.must_change_password;

  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-6 px-6 py-16">
      <div>
        <p className="text-xs font-medium uppercase tracking-widest text-neutral-500">
          {me.hotel.name}
        </p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">
          {forced ? "Задайте свой пароль" : "Смена пароля"}
        </h1>
        {forced && (
          <p className="mt-2 text-sm text-neutral-600">
            Вы вошли с паролем, который выдал администратор. Его знают другие люди, поэтому
            работать с ним нельзя — придумайте свой.
          </p>
        )}
      </div>
      <PasswordForm slug={slug} forced={forced} />
      {forced && <LogoutButton slug={slug} />}
    </main>
  );
}
