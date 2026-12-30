import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "盐AI · YAN AI",
  description: "盐AI · YAN AI 专业 AI 工作台：多模型对话、长期记忆、文件知识库",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#070b14",
};

// 首屏防闪：服务端不知道账号里的主题，先用上次缓存的主题铺上，等 /preferences 回来再以服务端为准。
const THEME_BOOTSTRAP = `(function () {
  try {
    var t = localStorage.getItem("yanai_theme");
    var ok = ["deep-space", "glass", "future-blue", "silver"];
    if (t && ok.indexOf(t) >= 0) document.documentElement.setAttribute("data-theme", t);
  } catch (e) {
    /* 隐私模式下 localStorage 不可用：保持默认主题即可，不影响功能 */
  }
})();`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN" data-theme="deep-space" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
