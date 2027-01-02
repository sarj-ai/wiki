import type { NextConfig } from "next";

const GOOGLE_FRAME_SRC = [
  "https://*.google.com",
  "https://*.gstatic.com",
  "https://*.googleusercontent.com",
].join(" ");

const GOOGLE_CONNECT_SRC = [
  "https://*.google.com",
  "https://*.googleapis.com",
  "https://*.googleusercontent.com",
  "https://*.gstatic.com",
].join(" ");

const BACKEND_API_ORIGIN = (() => {
  const raw = process.env["NEXT_PUBLIC_API_URL"] ?? "http://localhost:8000";
  try {
    return new URL(raw).origin;
  } catch {
    return "http://localhost:8000";
  }
})();

const IS_DEV = process.env.NODE_ENV !== "production";
const SCRIPT_SRC = IS_DEV
  ? "script-src 'self' 'unsafe-inline' 'unsafe-eval'"
  : "script-src 'self' 'unsafe-inline'";
const CSP_DIRECTIVES = [
  "default-src 'self'",
  SCRIPT_SRC,

  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https://*.google.com https://*.gstatic.com https://*.googleusercontent.com",
  "font-src 'self' data: https://*.gstatic.com",
  `connect-src 'self' ${BACKEND_API_ORIGIN} ${GOOGLE_CONNECT_SRC}`,
  `frame-src 'self' ${BACKEND_API_ORIGIN} ${GOOGLE_FRAME_SRC}`,
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self' https://accounts.google.com",
  "object-src 'none'",
].join("; ");

const SECURITY_HEADERS = [
  { key: "Content-Security-Policy", value: CSP_DIRECTIVES },
  {
    key: "Strict-Transport-Security",
    value: "max-age=31536000; includeSubDomains; preload",
  },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
  },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
] as const;

const OAUTH_POPUP_OPENER = {
  key: "Cross-Origin-Opener-Policy",
  value: "unsafe-none",
} as const;

const SAME_ORIGIN_FRAME_HEADERS = [
  {
    key: "Content-Security-Policy",
    value: CSP_DIRECTIVES.replace(
      "frame-ancestors 'none'",
      "frame-ancestors 'self'",
    ),
  },
  { key: "X-Frame-Options", value: "SAMEORIGIN" },
] as const;

const NEXT_CONFIG: NextConfig = {
  experimental: {
    optimizePackageImports: [
      "lucide-react",
      "radix-ui",
      "@dnd-kit/core",
      "@dnd-kit/sortable",
      "@dnd-kit/utilities",
    ],
  },
  headers: async () =>
    await Promise.resolve([
      {
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=86400, stale-while-revalidate=604800",
          },
          ...SECURITY_HEADERS,
        ],

        source: "/brand/:path*",
      },
      ...[
        "/brand/sarj-loader-12132f41.svg",
        "/brand/sarj-loader-still-12132f41.svg",
      ].map((source) => ({
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=31536000, immutable",
          },
          ...SECURITY_HEADERS,
        ],
        source,
      })),
      {
        headers: [
          { key: "Cache-Control", value: "no-cache, must-revalidate" },
          ...SECURITY_HEADERS,
        ],

        source: "/((?!_next/static|_next/image|brand/).*)",
      },
      {
        headers: [
          { key: "Cache-Control", value: "private, no-store" },
          ...SECURITY_HEADERS,
        ],
        source: "/health",
      },
      {
        headers: [
          { key: "Cache-Control", value: "private, no-store" },
          ...SAME_ORIGIN_FRAME_HEADERS,
        ],
        source: "/api/:path*",
      },
      {
        headers: [
          { key: "Cache-Control", value: "private, no-store" },
          {
            key: "Cross-Origin-Opener-Policy",
            value: "same-origin-allow-popups",
          },
          {
            key: "Content-Security-Policy",
            value: [
              "default-src 'self'",
              `${SCRIPT_SRC} https://apis.google.com https://accounts.google.com/gsi/client`,
              "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style",
              "img-src 'self' data: https://ssl.gstatic.com",
              "font-src 'self' data:",
              "connect-src 'self' https://accounts.google.com/gsi/",
              "frame-src https://docs.google.com https://accounts.google.com/gsi/ https://apis.google.com",
              "frame-ancestors 'none'",
              "base-uri 'self'",
              "form-action 'self'",
              "object-src 'none'",
            ].join("; "),
          },
        ],
        source: "/drive-picker",
      },
      ...["/", "/login"].map((source) => ({
        headers: [OAUTH_POPUP_OPENER],
        source,
      })),
      {
        headers: [
          ...SECURITY_HEADERS.filter(
            (header) =>
              !["Cross-Origin-Opener-Policy", "Referrer-Policy"].includes(
                header.key,
              ),
          ),
          { key: "Cache-Control", value: "private, no-store" },
          { key: "Referrer-Policy", value: "no-referrer" },
          OAUTH_POPUP_OPENER,
        ],
        source: "/mcp/:path*",
      },
    ]),
  output: "standalone",
  reactCompiler: true,
  typedRoutes: true,
};

export default NEXT_CONFIG;
