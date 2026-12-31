/** @type {import('next').NextConfig} */
// 前端通过同源 /backend/* 代理到 FastAPI，避免浏览器跨域，也便于手机端用同一地址访问。
// 子路径部署（例如挂在 https://域名/yanai/）时，用 NEXT_PUBLIC_BASE_PATH=/yanai 注入，
// basePath 与静态资源前缀会自动带上；不设该变量则保持根路径部署，不破坏原有访问方式。
const BASE_PATH = (process.env.NEXT_PUBLIC_BASE_PATH || "").replace(/\/+$/, "");
const API_PROXY_TARGET = process.env.API_PROXY_TARGET || "http://127.0.0.1:8000";

const nextConfig = {
  ...(BASE_PATH ? { basePath: BASE_PATH, assetPrefix: BASE_PATH } : {}),
  async rewrites() {
    return [{ source: "/backend/:path*", destination: `${API_PROXY_TARGET}/:path*` }];
  },
};

export default nextConfig;
