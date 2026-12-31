import React, { useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { API_BASE_INFO, api, ApiError, checkServer } from "../api/client";
import type { User } from "../api/types";
import { theme } from "../theme";

export function LoginScreen({ onLoggedIn }: { onLoggedIn: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conn, setConn] = useState<string | null>(
    API_BASE_INFO.warning ? API_BASE_INFO.warning : null,
  );
  const [probing, setProbing] = useState(false);

  const testConnection = async () => {
    setProbing(true);
    const result = await checkServer();
    setProbing(false);
    if (result.ok) {
      setConn(`已连接 ${API_BASE_INFO.baseUrl}（${result.latencyMs}ms，状态 ${result.status}）`);
    } else {
      setConn(`连接失败 ${API_BASE_INFO.baseUrl}：${result.error}`);
    }
  };

  async function submit() {
    if (!email.trim() || !password) {
      setError("请填写邮箱和密码");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result =
        mode === "login" ? await api.login(email.trim(), password) : await api.register(email.trim(), password);
      onLoggedIn(result.user);
    } catch (err) {
      if (err instanceof ApiError) setError(err.message);
      else setError(err instanceof Error ? err.message : "网络异常，请检查服务器地址");
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView
      behavior={Platform.OS === "ios" ? "padding" : undefined}
      style={styles.root}
    >
      <Text style={styles.brand}>盐AI</Text>
      <Text style={styles.sub}>原生客户端 · 同一账号与云端数据</Text>

      <View style={styles.card}>
        <Text style={styles.server}>{API_BASE_INFO.baseUrl}</Text>
        {conn ? <Text style={styles.conn}>{conn}</Text> : null}
        <Pressable onPress={testConnection} disabled={probing}>
          <Text style={styles.probe}>{probing ? "检测中…" : "检测服务器连接"}</Text>
        </Pressable>
        <Text style={styles.label}>邮箱</Text>
        <TextInput
          style={styles.input}
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          keyboardType="email-address"
          placeholder="you@example.com"
          placeholderTextColor={theme.textDim}
        />
        <Text style={styles.label}>密码</Text>
        <TextInput
          style={styles.input}
          value={password}
          onChangeText={setPassword}
          secureTextEntry
          placeholder="至少 8 位"
          placeholderTextColor={theme.textDim}
        />
        {error && <Text style={styles.error}>{error}</Text>}
        <Pressable style={[styles.button, busy && styles.buttonBusy]} onPress={submit} disabled={busy}>
          {busy ? (
            <ActivityIndicator color="#fff" />
          ) : (
            <Text style={styles.buttonText}>{mode === "login" ? "登录" : "注册并登录"}</Text>
          )}
        </Pressable>
        <Pressable
          onPress={() => {
            setMode(mode === "login" ? "register" : "login");
            setError(null);
          }}
        >
          <Text style={styles.switch}>
            {mode === "login" ? "还没有账号？去注册" : "已有账号？去登录"}
          </Text>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  server: { color: theme.textDim, fontSize: 12, marginBottom: 4 },
  conn: { color: theme.textDim, fontSize: 12, marginBottom: 6 },
  probe: { color: theme.accent, fontSize: 13, marginBottom: 10 },
  root: { flex: 1, backgroundColor: theme.bg, justifyContent: "center", padding: 24 },
  brand: { color: theme.text, fontSize: 32, fontWeight: "700", textAlign: "center" },
  sub: { color: theme.textDim, fontSize: 13, textAlign: "center", marginTop: 8, marginBottom: 28 },
  card: { backgroundColor: theme.panel, borderRadius: 16, padding: 20, borderWidth: 1, borderColor: theme.border },
  label: { color: theme.textDim, fontSize: 12, marginBottom: 6, marginTop: 12 },
  input: {
    backgroundColor: theme.panelSoft,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: theme.text,
    borderWidth: 1,
    borderColor: theme.border,
  },
  button: {
    marginTop: 20,
    backgroundColor: theme.accent,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: "center",
  },
  buttonBusy: { opacity: 0.7 },
  buttonText: { color: "#fff", fontSize: 15, fontWeight: "600" },
  switch: { color: theme.accent, textAlign: "center", marginTop: 14, fontSize: 13 },
  error: { color: theme.bad, fontSize: 12, marginTop: 12 },
});
