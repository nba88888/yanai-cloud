import React, { useState } from "react";
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from "react-native";

import { ApiError, auth, setServerBase } from "../api/client";
import type { Athlete } from "../api/types";
import { colors, spacing } from "../theme";
import { Btn, Card, Field, Muted, Title, styles as ui } from "./ui";

export default function LoginScreen({ onLoggedIn }: { onLoggedIn: (athlete: Athlete) => void }) {
  const [mode, setMode] = useState<"email" | "guest">("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState<string | null>(null);
  const [devCode, setDevCode] = useState<string | null>(null);
  const [server, setServer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: colors.bg }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
      <ScrollView contentContainerStyle={{ padding: spacing.lg, paddingTop: spacing.xl * 1.6 }}>
        <Text style={styles.brand}>YAN FITNESS</Text>
        <Text style={styles.tagline}>训练与饮食，一套身体档案，一个 AI 教练</Text>

        <Card style={{ marginTop: spacing.xl }}>
          <Title>用盐AI 账号登录</Title>
          <Muted>健身与饮食数据绑定你的账号：换手机用同一邮箱登录，数据还在。全部功能免费，没有订阅与扣费。</Muted>

          <View style={{ flexDirection: "row", marginTop: spacing.md }}>
            <Btn text="邮箱验证码" onPress={() => setMode("email")} tone={mode === "email" ? "strength" : "ghost"} />
            <View style={{ width: spacing.sm }} />
            <Btn text="先匿名体验" onPress={() => setMode("guest")} tone={mode === "guest" ? "strength" : "ghost"} />
          </View>

          {mode === "email" ? (
            <View style={{ marginTop: spacing.md }}>
              <Field label="邮箱" value={email} onChangeText={setEmail} placeholder="you@example.com" autoCapitalize="none" keyboardType="email-address" />
              {sent ? (
                <>
                  <Muted>{sent}</Muted>
                  {devCode ? <Muted>开发环境验证码：{devCode}</Muted> : null}
                  <Field label="6 位验证码" value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
                  <Btn text="登录" loading={busy} onPress={() => run(async () => onLoggedIn(await auth.verifyEmailCode(email.trim(), code.trim())))} />
                </>
              ) : (
                <Btn
                  text="获取验证码"
                  loading={busy}
                  onPress={() =>
                    run(async () => {
                      const res = await auth.requestEmailCode(email.trim().toLowerCase());
                      setSent(res.message || "验证码已发送，请查收邮件。");
                      setDevCode(res.dev_code ?? null);
                    })
                  }
                />
              )}
            </View>
          ) : (
            <View style={{ marginTop: spacing.md }}>
              <Muted>匿名身份只在这台手机上；之后可以在「我的」里用邮箱登录，数据会跟到同一账号。</Muted>
              <Btn text="匿名开始" loading={busy} onPress={() => run(async () => onLoggedIn(await auth.guest()))} />
            </View>
          )}

          {error ? <Text style={styles.error}>{error}</Text> : null}
        </Card>

        <Card>
          <Title>服务器地址（可选）</Title>
          <Muted>正式安装包已内置服务器地址，通常不用填。这里仅用于在开发或自签测试时指向你自己的服务器。</Muted>
          <Field label="服务器地址" value={server} onChangeText={setServer} placeholder="https://api.example.com" autoCapitalize="none" />
          <Btn
            text="保存地址"
            tone="ghost"
            onPress={() =>
              run(async () => {
                await setServerBase(server);
                setError(null);
                setSent(null);
              })
            }
          />
        </Card>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  brand: { color: colors.text, fontSize: 30, fontWeight: "800", letterSpacing: 1.2 },
  tagline: { color: colors.muted, fontSize: 14, marginTop: 8 },
  error: { color: colors.danger, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
});
