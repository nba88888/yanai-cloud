import React, { useCallback, useEffect, useState } from "react";
import { API_BASE_INFO, assertBootConfig } from "./src/api/client";
import { ActivityIndicator, StatusBar, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import { api, loadToken, setUnauthorizedHandler } from "./src/api/client";
import type { User } from "./src/api/types";
import { ChatScreen } from "./src/screens/ChatScreen";
import { LoginScreen } from "./src/screens/LoginScreen";
import { theme } from "./src/theme";

type Boot = "loading" | "loggedOut" | "loggedIn";

export default function App() {
  const [boot, setBoot] = useState<Boot>("loading");
  const [configError, setConfigError] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);

  const logout = useCallback(async () => {
    setUser(null);
    setBoot("loggedOut");
    await api.logout().catch(() => undefined);
  }, []);

  useEffect(() => {
    // fail closed：release 包若仍指向回环地址，直接停在配置错误页，不进入登录流程。
    try {
      assertBootConfig();
    } catch (error) {
      setConfigError(error instanceof Error ? error.message : String(error));
      setBoot("loggedOut");
      return;
    }
    setUnauthorizedHandler(() => {
      setUser(null);
      setBoot("loggedOut");
    });
    (async () => {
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
    })();
    return () => setUnauthorizedHandler(null);
  }, []);

  return (
    <SafeAreaProvider>
      <StatusBar barStyle="light-content" backgroundColor={theme.bg} />
      <SafeAreaView style={styles.safe} edges={["top", "bottom"]}>
        {boot === "loading" && (
          <View style={styles.center}>
            <ActivityIndicator color={theme.accent} />
            <Text style={styles.hint}>正在恢复登录状态…</Text>
          </View>
        )}
        {configError && (
          <View style={{ padding: 24, flex: 1, justifyContent: "center" }}>
            <Text style={{ color: "#f87171", fontSize: 16, marginBottom: 8 }}>API 配置缺失</Text>
            <Text style={{ color: "#94a3b8", fontSize: 13 }}>{configError}</Text>
            <Text style={{ color: "#64748b", fontSize: 12, marginTop: 12 }}>
              当前地址：{API_BASE_INFO.baseUrl}
            </Text>
          </View>
        )}

        {boot === "loggedOut" && !configError && (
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
  center: { flex: 1, alignItems: "center", justifyContent: "center", gap: 10 },
  hint: { color: theme.textDim, fontSize: 12 },
});
