import type { NextConfig } from "next";

const isDev = process.env.NODE_ENV === "development";
const backendOrigin = process.env.LOCAL_BACKEND_URL || "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  ...(isDev ? {} : { output: "export" }),
  images: {
    unoptimized: true,
  },
  ...(isDev
    ? {
        async rewrites() {
          return [
            {
              source: "/api/:path*",
              destination: `${backendOrigin}/api/:path*`,
            },
            {
              source: "/webhook",
              destination: `${backendOrigin}/webhook`,
            },
            {
              source: "/telegram/webhook",
              destination: `${backendOrigin}/telegram/webhook`,
            },
          ];
        },
      }
    : {}),
};

export default nextConfig;
