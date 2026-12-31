import type { NextConfig } from "next";

const BACKEND_URL = (process.env.BACKEND_URL || "http://127.0.0.1:8080").replace(/\/$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  // The dev badge sits on top of Settings in the menu. Errors are still shown without it.
  devIndicators: false,
  // Next cuts proxied requests off after 30 s by default; replies from a local model can take longer.
  // Keep this above the backend's graph_timeout_seconds (150 s).
  experimental: { proxyTimeout: 180_000 },
  async rewrites() {
    // Same-origin proxy: the browser only ever talks to the Next server, which forwards
    // API calls to the FastAPI backend (so the httpOnly auth cookie stays first-party).
    return [{ source: "/api/backend/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
};

export default nextConfig;
