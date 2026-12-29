import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "盐AI · YAN AI",
  description: "盐AI · YAN AI 专业 AI 工作台：多模型对话、长期记忆、文件知识库",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN" data-theme="deep-space"><body>{children}</body></html>;
}
