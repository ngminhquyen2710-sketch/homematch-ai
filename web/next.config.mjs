const rawApiTarget = process.env.HM_API_INTERNAL || (process.env.NODE_ENV === "development" ? "http://127.0.0.1:8000" : "http://api:8000");
const apiTarget = /^https?:\/\//.test(rawApiTarget) ? rawApiTarget.replace(/\/+$/, "") : `https://${rawApiTarget.replace(/\/+$/, "")}`;
// Sale AI (thu muc sale_ai/): Copilot + tim can cho trang /staff/chat

const config = {
  distDir: process.env.HM_NEXT_DIST_DIR || ".next",
  output: "standalone",
  compress: false,
  // Sale AI tim can bang LLM co the mat >30s (mac dinh cua proxy) khi Groq cham / bi gioi han token
  experimental: { proxyTimeout: 120_000 },
  async rewrites() {
    return [
      { source: "/api/payment-demo/:path*", destination: apiTarget + "/api/payment-demo/:path*" },
      { source: "/api/public/v1/:path*", destination: apiTarget + "/api/public/v1/:path*" },
      { source: "/api/hm/:path*", destination: apiTarget + "/api/hm/:path*" },
      { source: "/health", destination: apiTarget + "/health" },
      { source: "/api/ai/:path*", destination: apiTarget + "/api/hm/sale-ai/:path*" }
    ];
  },
  async redirects() {
    return [
      { source: '/legacy-homematch/:path*', destination: '/agencies/legacy-homematch/:path*', permanent: false },
      { source: "/projects", destination: "/#du-an", permanent: false },
      { source: "/du-an", destination: "/#du-an", permanent: false }
    ];
  },
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Cache-Control", value: "no-store" }
      ]
    }];
  }
};
export default config;
