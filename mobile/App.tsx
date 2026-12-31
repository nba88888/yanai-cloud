import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiBaseInfo, connectWithRetry, hasServerBase, loadServerBase } from "./src/api/client";
import { ActivityIndicator, StatusBar, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import { api, loadToken, setUnauthorizedHandler } from "./src/api/client";
import type { User } from "./src/api/types";
import { ChatScreen } from "./src/screens/ChatScreen";
import { ConnectingScreen } from "./src/screens/ConnectingScreen";
import { ServerSetupScreen } from "./src/screens/ServerSetupScreen";
import { LoginScreen } from "./src/screens/LoginScreen";
import { theme } from "./src/theme";

/**
 * loading      恢复本地状态
 * connecting   启动即连正式服务器（失败自动重试）
 * offline      连不上，显示中文原因 + 重试按钮
 * misconfigured 正式版安装包未内置服务器地址（构建配置缺失，不应出现在正式包）
 * needsSetup   仅开发环境：本地调试时允许手动填写地址
 * loggedOut / loggedIn
 */
type Boot = "loading" | "connecting" | "offline" | "misconfigured" | "needsSetup" | "loggedOut" | "loggedIn";

export default function App() {
  const [boot, setBoot] = useState<Boot>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [attemptTotal, setAttemptTotal] = useState(3);
  const [connectError, setConnectError] = useState<string | null>(null);
  const alive = useRef(true);

  const logout = useCallback(async () => {
    setUser(null);
    setBoot("loggedOut");
    await api.logout().catch(() => undefined);
  }, []);

  const connect = useCallback(async () => {
    setConnectError(null);
    setAttempt(1);
    setBoot("connecting");
    const result = await connectWithRetry((info) => {
      if (!alive.current) return;
      setAttempt(info.attempt);
      setAttemptTotal(info.total);
    });
    if (!alive.current) return;
    setAttemptTotal(result.attempts || 1);
    if (!result.ok) {
      setConnectError(result.error ?? "未知错误");
      setBoot("offline");
      return;
    }
    const token = await loadToken();
    if (!token) {
      setBoot("loggedOut");
      return;
    }
    try {
      const me = await api.me();
      setUser(me);
      setBoot("loggedIn");
    } catch {
      // 令牌过期/被撤销：回到登录页，不假装已登录
      setBoot("loggedOut");
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    setUnauthorizedHandler(() => {
      setUser(null);
      setBoot("loggedOut");
    });
    (async () => {
      await loadServerBase();
      if (!hasServerBase()) {
        // 正式版必须内置地址；没有就是构建配置缺失，绝不让人去手填网址。
        setBoot(__DEV__ ? "needsSetup" : "misconfigured");
        return;
      }
      await connect();
    })();
    return () => {
      alive.current = false;
      setUnauthorizedHandler(null);
    };
  }, [connect]);

  return (
    <SafeAreaProvider>
      <StatusBar barStyle="light-content" backgroundColor={theme.bg} />
      <SafeAreaView style={styles.safe} edges={["top", "bottom"]}>
        {boot === "loading" && (
          <View style={styles.center}>
            <ActivityIndicator color={theme.accent} />
            <Text style={styles.hint}>正在启动…</Text>
          </View>
        )}

        {boot === "connecting" && (
          <ConnectingScreen attempt={attempt} total={attemptTotal} error={null} onRetry={connect} retrying={false} />
        )}

        {boot === "offline" && (
          <ConnectingScreen
            attempt={attempt}
            total={attemptTotal}
            error={connectError}
            onRetry={connect}
            retrying={false}
          />
        )}

        {boot === "misconfigured" && (
          <View style={styles.center}>
            <Text style={styles.title}>安装包缺少服务器地址</Text>
            <Text style={styles.hint}>
              这是构建配置缺失，不是你的操作问题。请联系维护者用正式地址重新打包。
            </Text>
          </View>
        )}

        {boot === "needsSetup" && (
          <ServerSetupScreen
            onConfigured={() => {
              setBoot("loggedOut");
            }}
          />
        )}

        {boot === "loggedOut" && (
          <LoginScreen
            onLoggedIn={(u) => {
              setUser(u);
              setBoot("loggedIn");
            }}
          />
        )}
        {boot === "loggedIn" && <ChatScreen onLogout={logout} />}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: theme.bg },
  center: { flex: 1, alignItems: "center", justifyContent: "center", gap: 10, padding: 24 },
  title: { color: theme.text, fontSize: 16, fontWeight: "600" },
  hint: { color: theme.textDim, fontSize: 12, textAlign: "center", lineHeight: 18 },
});

// 保持 apiBaseInfo 被引用，避免未使用告警；调试时可在日志里看到当前地址来源。
void apiBaseInfo;
