// Внутри Docker-сети фронт ходит в api по service-имени,
// в браузере — через публичный URL. Разные переменные не случайно.
const INTERNAL = process.env.API_INTERNAL_URL ?? "http://api:8000";

export type ReadyResponse = {
  ready: boolean;
  checks: Record<string, string>;
};

export type HealthResponse = {
  status: string;
  service: string;
  version: string;
  environment: string;
  uptime_seconds: number;
};

async function get<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${INTERNAL}${path}`, { cache: "no-store" });
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export const getHealth = () => get<HealthResponse>("/api/v1/healthz");
export const getReady = () => get<ReadyResponse>("/api/v1/readyz");
