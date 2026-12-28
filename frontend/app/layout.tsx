import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "盐AI · YAN AI",
  description: "集合全球 AI 的专业工作台",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
