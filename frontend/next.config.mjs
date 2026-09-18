// Браузер ходит в API через тот же origin, что и фронт (/api/* → API).
// Зачем: cookie сессии и csrf_token — first-party и SameSite=Strict, JS фронта может
// прочитать csrf_token для заголовка X-CSRF-Token, CORS не нужен. В проде тот же
// маршрут /api делает reverse proxy (Caddy/nginx) — фронт и API на одном домене.
const API_INTERNAL_URL = process.env.API_INTERNAL_URL ?? "http://api:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_INTERNAL_URL}/api/:path*` }];
  },
};

export default nextConfig;
