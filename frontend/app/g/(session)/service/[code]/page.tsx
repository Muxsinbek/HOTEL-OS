import { ServiceForm } from "@/app/g/(session)/service/[code]/ServiceForm";
import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { guestServices } from "@/lib/guest-server";

export default async function ServicePage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = await params;
  const services = await guestServices();
  if (services.status === "no-session") return null; // покажет layout

  const service = services.data.find((item) => item.code === code);
  if (!service) {
    // Услугу выключили, пока гость шёл сюда из меню (или ссылка из старой заявки).
    return (
      <ErrorScreen
        titleKey="error.service.title"
        bodyKey="error.service.body"
        action={{ labelKey: "error.toServices", href: "/g" }}
      />
    );
  }

  return <ServiceForm service={service} />;
}
