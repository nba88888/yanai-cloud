/** @type {import('next').NextConfig} */
// 前端通过同源 /backend/* 代理到 FastAPI，避免浏览器跨域，也便于手机端用同一地址访问
const API_PROXY_TARGET = process.env.API_PROXY_TARGET || "http://127.0.0.1:8000";

const nextConfig = {
  async rewrites() {
    return [{ source: "/backend/:path*", destination: `${API_PROXY_TARGET}/:path*` }];
  },
};

export default nextConfig;
