import { RequestList } from "@/app/g/(session)/requests/RequestList";
import { guestRequests, guestServices } from "@/lib/guest-server";

export default async function RequestsPage() {
  const [requests, services] = await Promise.all([guestRequests(), guestServices()]);
  if (requests.status === "no-session" || services.status === "no-session") return null;

  const titles = Object.fromEntries(
    services.data.map((service) => [service.code, service.title]),
  );
  return <RequestList initial={requests.data} titles={titles} />;
}
