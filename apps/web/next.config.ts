import type { NextConfig } from "next";

// The browser talks to the API through this app's own origin (/api/v1/...), so the API's
// httpOnly auth cookies and its CSRF origin check work without cross-site cookies.
const API_URL = process.env.CORTEXBI_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // The Docker image runs Next's self-contained server; local builds keep the default output
  // (standalone output needs symlinks, which Windows only allows in Developer Mode).
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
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
