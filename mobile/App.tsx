import React, { useCallback, useEffect, useState } from "react";
import { apiBaseInfo, hasServerBase, loadServerBase } from "./src/api/client";
import { ActivityIndicator, StatusBar, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import { api, loadToken, setUnauthorizedHandler } from "./src/api/client";
import type { User } from "./src/api/types";
import { ChatScreen } from "./src/screens/ChatScreen";
import { ServerSetupScreen } from "./src/screens/ServerSetupScreen";
import { LoginScreen } from "./src/screens/LoginScreen";
import { theme } from "./src/theme";

type Boot = "loading" | "needsSetup" | "loggedOut" | "loggedIn";

export default function App() {
  const [boot, setBoot] = useState<Boot>("loading");
  const [user, setUser] = useState<User | null>(null);

  const logout = useCallback(async () => {
    setUser(null);
    setBoot("loggedOut");
    await api.logout().catch(() => undefined);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      setBoot("loggedOut");
    });
    (async () => {
      // fail closed：没有可用服务器地址时先让用户填写正式地址，不进入登录流程。
      await loadServerBase();
      if (!hasServerBase()) {
        setBoot("needsSetup");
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
  center: { flex: 1, alignItems: "center", justifyContent: "center", gap: 10 },
  hint: { color: theme.textDim, fontSize: 12 },
});
