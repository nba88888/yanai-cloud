import React, { useState } from "react";
import {
  KeyboardAvoidingView,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { ApiBaseConfigError, checkServer, saveServerBase } from "../api/client";
import { theme } from "../theme";

/**
 * 首次启动（或未配置服务器时）显示的服务器配置页。
 * 只接受真实 https/http 地址，明确拒绝 localhost / 127.0.0.1 等回环地址，
 * 保存前会真实请求 /health 做连接检测。
 */
export function ServerSetupScreen({ onConfigured }: { onConfigured: () => void }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const probe = async () => {
    setError(null);
    setMessage(null);
    try {
      await saveServerBase(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    }
    setBusy(true);
    const result = await checkServer();
    setBusy(false);
    if (result.ok) {
      setMessage(`连接成功（${result.latencyMs}ms，状态 ${result.status}）`);
      return true;
    }
    setError(`连接失败：${result.error}`);
    return false;
  };

  const submit = async () => {
    const ok = await probe();
    if (ok) onConfigured();
  };

  return (
    <KeyboardAvoidingView
      style={styles.wrap}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <View style={styles.card}>
        <Text style={styles.title}>配置盐AI 服务器</Text>
        <Text style={styles.desc}>
          请输入正式云端地址（例如 https://ai.example.com）。不接受 localhost、127.0.0.1 等本机地址。
        </Text>
        <TextInput
          style={styles.input}
          value={url}
          onChangeText={setUrl}
          placeholder="https://"
          placeholderTextColor={theme.textDim}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="url"
        />
        {error ? <Text style={styles.error}>{error}</Text> : null}
        {message ? <Text style={styles.ok}>{message}</Text> : null}
        <Pressable style={[styles.button, busy && styles.buttonBusy]} onPress={submit} disabled={busy}>
          <Text style={styles.buttonText}>{busy ? "检测中…" : "保存并连接"}</Text>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  wrap: { flex: 1, justifyContent: "center", padding: 20, backgroundColor: theme.bg },
  card: { backgroundColor: theme.panel, borderRadius: 16, padding: 20 },
  title: { color: theme.text, fontSize: 18, fontWeight: "600", marginBottom: 8 },
  desc: { color: theme.textDim, fontSize: 13, lineHeight: 19, marginBottom: 14 },
  input: {
    backgroundColor: theme.bg,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 12,
    color: theme.text,
    fontSize: 15,
    marginBottom: 12,
  },
  error: { color: "#f87171", fontSize: 13, marginBottom: 10 },
  ok: { color: "#34d399", fontSize: 13, marginBottom: 10 },
  button: { backgroundColor: theme.accent, borderRadius: 10, paddingVertical: 13, alignItems: "center" },
  buttonBusy: { opacity: 0.6 },
  buttonText: { color: "#0b1220", fontWeight: "600", fontSize: 15 },
});
