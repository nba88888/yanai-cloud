import React from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from "react-native";

import { theme } from "../theme";

/**
 * 启动连接页：正式版安装包内置服务器地址，安装后直接连。
 * 连不上时显示中文原因并提供"重试"，不会把人丢在一个要填网址的框里。
 */
export function ConnectingScreen({
  attempt,
  total,
  error,
  onRetry,
  retrying,
}: {
  attempt: number;
  total: number;
  error: string | null;
  onRetry: () => void;
  retrying: boolean;
}) {
  if (!error) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.accent} />
        <Text style={styles.title}>正在连接盐AI 服务器…</Text>
        <Text style={styles.hint}>
          {total > 1 ? `第 ${Math.max(attempt, 1)} / ${total} 次尝试` : "正在检测服务器状态"}
        </Text>
      </View>
    );
  }
  return (
    <View style={styles.center}>
      <Text style={styles.title}>暂时连不上盐AI 服务器</Text>
      <Text style={styles.error}>原因：{error}</Text>
      <Text style={styles.hint}>请确认手机已联网后重试；多次失败请联系维护者。</Text>
      <Pressable style={[styles.button, retrying && styles.busy]} onPress={onRetry} disabled={retrying}>
        <Text style={styles.buttonText}>{retrying ? "正在重试…" : "重新连接"}</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 24, backgroundColor: theme.bg },
  title: { color: theme.text, fontSize: 16, fontWeight: "600", marginTop: 14, marginBottom: 8 },
  hint: { color: theme.textDim, fontSize: 12, textAlign: "center", lineHeight: 18 },
  error: { color: "#f87171", fontSize: 13, textAlign: "center", marginBottom: 8, lineHeight: 19 },
  button: {
    marginTop: 18,
    backgroundColor: theme.accent,
    borderRadius: 10,
    paddingVertical: 12,
    paddingHorizontal: 36,
  },
  busy: { opacity: 0.6 },
  buttonText: { color: "#0b1220", fontWeight: "600", fontSize: 15 },
});
