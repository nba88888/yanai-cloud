import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, StatusBar, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import {
  api,
  apiBaseInfo,
  connectWithRetry,
  hasServerBase,
  loadRefreshToken,
  loadServerBase,
  loadToken,
  setUnauthorizedHandler,
} from "./src/api/client";
import type { User } from "./src/api/types";
import * as Linking from "expo-linking";
import { isBiometricEnabled, unlockWithBiometrics } from "./src/auth/biometric";
import { parseMagicToken, shouldPromptBiometric as needUnlock } from "./src/auth/policy";
import { ChatScreen } from "./src/screens/ChatScreen";
import { ConnectingScreen } from "./src/screens/ConnectingScreen";
import { ServerSetupScreen } from "./src/screens/ServerSetupScreen";
import { LoginScreen } from "./src/screens/LoginScreen";
import { TransferApproveScreen } from "./src/screens/TransferApproveScreen";
import { TransferNewDeviceScreen } from "./src/screens/TransferNewDeviceScreen";
import { theme } from "./src/theme";

/**
 * loading      恢复本地状态（是否已有会话、是否开启生物识别）
 * connecting   启动即连正式服务器（失败自动重试）
 * offline      连不上，显示中文原因 + 重试按钮
 * misconfigured 正式版安装包未内置服务器地址（构建配置缺失，不应出现在正式包）
 * needsSetup   仅开发环境：本地调试时允许手动填写地址
 * locked       已开启 Face ID/指纹，等本机确认
 * login        访客入口 / 绑定邮箱
 * loggedIn
 */
type Boot =
  | "loading"
  | "connecting"
  | "offline"
  | "misconfigured"
  | "needsSetup"
  | "locked"
  | "login"
  | "transferNew"   // 新设备：展示二维码等旧设备批准
  | "transferApprove" // 旧设备：扫码并明确批准
  | "loggedIn";

export default function App() {
  const [boot, setBoot] = useState<Boot>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [binding, setBinding] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [attemptTotal, setAttemptTotal] = useState(3);
  const [connectError, setConnectError] = useState<string | null>(null);
  const alive = useRef(true);

  const logout = useCallback(async () => {
    setUser(null);
    setBinding(false);
    setBoot("login");
    await api.logout().catch(() => undefined);
  }, []);

  /**
   * 有本地令牌就先验一次；令牌过期用刷新令牌续期（保持登录）；
   * 都没有就自动开一个访客身份，让用户马上能用，不先逼他登录。
   */
  const ensureSession = useCallback(async (): Promise<User | null> => {
    const token = await loadToken();
    if (token) {
      try {
        return await api.me();
      } catch {
        // 继续尝试刷新
      }
    }
    const refresh = await loadRefreshToken();
    if (refresh) {
      const renewed = await api.refresh();
      if (renewed) return renewed.user;
    }
    try {
      const guest = await api.guest();
      return guest.user;
    } catch {
      return null;
    }
  }, []);

  const enterApp = useCallback(async () => {
    const me = await ensureSession();
    if (!alive.current) return;
    if (!me) {
      setBoot("login");
      return;
    }
    setUser(me);
    const enabled = await isBiometricEnabled();
    if (needUnlock(enabled, true)) {
      setBoot("locked");
      const ok = await unlockWithBiometrics();
      if (!alive.current) return;
      setBoot(ok ? "loggedIn" : "locked");
      return;
    }
    setBoot("loggedIn");
  }, [ensureSession]);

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
    // 邮件里的登录链接：应用被链接唤起时直接换登录态
    const url = await Linking.getInitialURL().catch(() => null);
    const token = parseMagicToken(url);
    if (token) {
      const linked = await api.verifyMagicLink(token).catch(() => null);
      if (linked) {
        setUser(linked.user);
        setBoot("loggedIn");
        return;
      }
    }
    await enterApp();
  }, [enterApp]);

  useEffect(() => {
    alive.current = true;
    setUnauthorizedHandler(() => {
      setUser(null);
      setBinding(false);
      setBoot("login");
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
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (boot === "loading") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <View style={styles.center}>
          <ActivityIndicator color={theme.accent} />
        </View>
      </SafeAreaProvider>
    );
  }

  if (boot === "connecting") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <ConnectingScreen
          attempt={attempt}
          total={attemptTotal}
          error={connectError}
          retrying={false}
          onRetry={() => void connect()}
        />
      </SafeAreaProvider>
    );
  }

  if (boot === "offline") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <View style={styles.center}>
          <Text style={styles.title}>暂时连不上服务器</Text>
          <Text style={styles.body}>{connectError ?? "网络异常"}</Text>
          <Text style={styles.dim}>{apiBaseInfo().baseUrl}</Text>
          <Pressable style={styles.button} onPress={() => void connect()}>
            <Text style={styles.buttonText}>重新连接</Text>
          </Pressable>
        </View>
      </SafeAreaProvider>
    );
  }

  if (boot === "misconfigured") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <View style={styles.center}>
          <Text style={styles.title}>安装包缺少服务器地址</Text>
          <Text style={styles.body}>这是打包配置问题，需要重新出正式包，不需要你手动填写。</Text>
        </View>
      </SafeAreaProvider>
    );
  }

  if (boot === "needsSetup") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <SafeAreaView style={styles.flex}>
          <ServerSetupScreen onConfigured={() => void connect()} />
        </SafeAreaView>
      </SafeAreaProvider>
    );
  }

  if (boot === "locked") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <View style={styles.center}>
          <Text style={styles.title}>已锁定</Text>
          <Text style={styles.body}>需要面容 ID 或指纹确认后才能继续使用。</Text>
          <Pressable
            style={styles.button}
            onPress={async () => {
              const ok = await unlockWithBiometrics();
              setBoot(ok ? "loggedIn" : "locked");
            }}
          >
            <Text style={styles.buttonText}>再试一次</Text>
          </Pressable>
          <Pressable onPress={() => void logout()}>
            <Text style={styles.dimLink}>退出登录</Text>
          </Pressable>
        </View>
      </SafeAreaProvider>
    );
  }

  if (boot === "login") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <SafeAreaView style={styles.flex}>
          <LoginScreen
            currentUser={binding ? user : null}
            bindMode={binding}
            onLoggedIn={(next) => {
              setUser(next);
              setBinding(false);
              setBoot("loggedIn");
            }}
            onSkipGuest={() => void enterApp()}
            onTransferDevice={() => setBoot("transferNew")}
          />
        </SafeAreaView>
      </SafeAreaProvider>
    );
  }

  if (boot === "transferNew") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <SafeAreaView style={styles.flex}>
          <TransferNewDeviceScreen
            onCancel={() => void enterApp()}
            onClaimed={(next) => {
              setUser(next);
              setBoot("loggedIn");
            }}
          />
        </SafeAreaView>
      </SafeAreaProvider>
    );
  }

  if (boot === "transferApprove") {
    return (
      <SafeAreaProvider>
        <StatusBar barStyle="light-content" />
        <SafeAreaView style={styles.flex}>
          <TransferApproveScreen onBack={() => setBoot("loggedIn")} onApproved={() => setBoot("loggedIn")} />
        </SafeAreaView>
      </SafeAreaProvider>
    );
  }

  return (
    <SafeAreaProvider>
      <StatusBar barStyle="light-content" />
      <SafeAreaView style={styles.flex}>
        <ChatScreen
          user={user}
          onLogout={() => void logout()}
          onBindAccount={() => {
            setBinding(true);
            setBoot("login");
          }}
          onApproveDevice={() => setBoot("transferApprove")}
        />
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, backgroundColor: theme.bg },
  center: { flex: 1, backgroundColor: theme.bg, alignItems: "center", justifyContent: "center", padding: 28 },
  title: { color: theme.text, fontSize: 20, fontWeight: "600", marginBottom: 12, textAlign: "center" },
  body: { color: theme.textDim, fontSize: 14, lineHeight: 22, textAlign: "center", marginBottom: 10 },
  dim: { color: theme.textDim, fontSize: 12, marginBottom: 22 },
  button: {
    marginTop: 12,
    backgroundColor: theme.accent,
    borderRadius: 12,
    paddingHorizontal: 28,
    paddingVertical: 13,
  },
  buttonText: { color: "#fff", fontSize: 15, fontWeight: "600" },
  dimLink: { color: theme.textDim, fontSize: 13, marginTop: 18 },
});
