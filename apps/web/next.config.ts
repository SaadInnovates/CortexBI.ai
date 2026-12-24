import type { NextConfig } from "next";

// The browser talks to the API through this app's own origin (/api/v1/...), so the API's
// httpOnly auth cookies and its CSRF origin check work without cross-site cookies.
const API_URL = process.env.CORTEXBI_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${API_URL}/api/v1/:path*` }];
  },
};

export default nextConfig;
