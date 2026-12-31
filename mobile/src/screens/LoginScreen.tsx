import React, { useEffect, useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { api, ApiError, apiBaseInfo, checkServer } from "../api/client";
import type { User } from "../api/types";
import { bindSuccessMessage, isGuest, normalizeCode, primaryActionLabel, validateEmail } from "../auth/policy";
import { theme } from "../theme";

type Props = {
  onLoggedIn: (user: User) => void;
  /** 当前身份（访客绑定时传入） */
  currentUser?: User | null;
  /** 允许"先体验"时显示访客入口 */
  onSkipGuest?: () => void;
  /** 进来就是绑定流程 */
  bindMode?: boolean;
  /** 换新手机：用旧设备授权这台设备，不新建身份 */
  onTransferDevice?: () => void;
};

/**
 * 登录页：默认只让用户做一件事——填邮箱、收一条验证码。
 * 密码登录收在次级入口里，不打扰第一次使用的人。
 */
export function LoginScreen({ onLoggedIn, currentUser, onSkipGuest, bindMode, onTransferDevice }: Props) {
  const binding = bindMode ?? isGuest(currentUser ?? null);
  const [stage, setStage] = useState<"email" | "code" | "password">("email");
  const [email, setEmail] = useState(currentUser?.email ?? "");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [devCode, setDevCode] = useState<string | null>(null);
  const [cooldown, setCooldown] = useState(0);
  const [conn, setConn] = useState<string | null>(apiBaseInfo().warning ?? null);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setTimeout(() => setCooldown((v) => v - 1), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  async function sendCode() {
    const problem = validateEmail(email);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.requestEmailCode(email.trim(), binding ? "upgrade" : "login");
      setStage("code");
      setHint(res.message);
      setDevCode(res.dev_code ?? null);
      setCooldown(60);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "网络异常，请稍后重试");
    } finally {
      setBusy(false);
    }
  }

  async function submitCode() {
    setBusy(true);
    setError(null);
    try {
      const res = await api.verifyEmailCode(email.trim(), normalizeCode(code), binding);
      setHint(binding ? bindSuccessMessage(email.trim()) : "登录成功");
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "网络异常，请稍后重试");
    } finally {
      setBusy(false);
    }
  }

  async function submitPassword() {
    if (!email.trim() || !password) {
      setError("请填写邮箱和密码");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.login(email.trim(), password);
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "网络异常，请稍后重试");
    } finally {
      setBusy(false);
    }
  }

  async function enterAsGuest() {
    setBusy(true);
    setError(null);
    try {
      const res = await api.guest();
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "暂时连不上服务器，请稍后重试");
    } finally {
      setBusy(false);
    }
  }

  async function testConnection() {
    const result = await checkServer();
    setConn(result.ok ? `已连接 ${apiBaseInfo().baseUrl}` : `连接失败：${result.error}`);
  }

  return (
    <KeyboardAvoidingView
      behavior={Platform.OS === "ios" ? "padding" : undefined}
      style={styles.root}
    >
      <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
        <View style={styles.brand}>
          <View style={styles.mark} />
          <Text style={styles.brandName}>盐AI</Text>
          <Text style={styles.tagline}>
            {binding ? "绑定邮箱，已有聊天和记忆都会保留" : "填个邮箱，收一条验证码就能用，不需要记密码"}
          </Text>
        </View>

        <View style={styles.card}>
          {stage !== "password" ? (
            <>
              <Text style={styles.label}>邮箱</Text>
              <TextInput
                value={email}
                onChangeText={setEmail}
                placeholder="you@example.com"
                placeholderTextColor={theme.textDim}
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="email-address"
                editable={!busy}
                style={styles.input}
              />
              {stage === "code" && (
                <>
                  <Text style={[styles.label, { marginTop: 18 }]}>验证码</Text>
                  <TextInput
                    value={code}
                    onChangeText={(v) => setCode(normalizeCode(v))}
                    placeholder="6 位数字"
                    placeholderTextColor={theme.textDim}
                    keyboardType="number-pad"
                    maxLength={6}
                    editable={!busy}
                    style={[styles.input, styles.codeInput]}
                  />
                  {devCode && __DEV__ && (
                    <Text style={styles.devHint}>开发环境验证码：{devCode}</Text>
                  )}
                </>
              )}

              <Pressable
                onPress={() => void (stage === "email" ? sendCode() : submitCode())}
                disabled={busy || (stage === "email" && cooldown > 0)}
                style={[styles.primary, (busy || (stage === "email" && cooldown > 0)) && styles.primaryDim]}
              >
                {busy ? (
                  <ActivityIndicator color="#fff" />
                ) : (
                  <Text style={styles.primaryText}>
                    {stage === "email"
                      ? cooldown > 0
                        ? `${cooldown} 秒后可重新发送`
                        : "发送验证码"
                      : primaryActionLabel(binding)}
                  </Text>
                )}
              </Pressable>

              {stage === "code" && (
                <Pressable onPress={() => (cooldown > 0 ? undefined : void sendCode())} disabled={cooldown > 0}>
                  <Text style={[styles.linkSmall, cooldown > 0 && styles.linkDim]}>
                    {cooldown > 0 ? `${cooldown} 秒后可重新发送` : "没收到？重新发送"}
                  </Text>
                </Pressable>
              )}
              {stage === "code" && (
                <Pressable onPress={() => setStage("email")}>
                  <Text style={styles.linkSmall}>换个邮箱</Text>
                </Pressable>
              )}
              {stage === "email" && (
                <Pressable onPress={() => setStage("password")}>
                  <Text style={styles.linkSmall}>我有密码，改用密码登录</Text>
                </Pressable>
              )}
            </>
          ) : (
            <>
              <Text style={styles.label}>邮箱</Text>
              <TextInput
                value={email}
                onChangeText={setEmail}
                placeholder="you@example.com"
                placeholderTextColor={theme.textDim}
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="email-address"
                editable={!busy}
                style={styles.input}
              />
              <Text style={[styles.label, { marginTop: 18 }]}>密码</Text>
              <TextInput
                value={password}
                onChangeText={setPassword}
                placeholder="输入密码"
                placeholderTextColor={theme.textDim}
                secureTextEntry
                editable={!busy}
                style={styles.input}
              />
              <Pressable onPress={() => void submitPassword()} disabled={busy} style={styles.primary}>
                {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.primaryText}>登录</Text>}
              </Pressable>
              <Pressable onPress={() => setStage("email")}>
                <Text style={styles.linkSmall}>改用验证码登录（推荐）</Text>
              </Pressable>
            </>
          )}

          {error && <Text style={styles.error}>{error}</Text>}
          {hint && !error && <Text style={styles.hint}>{hint}</Text>}
        </View>

        {!binding && onSkipGuest && (
          <Pressable onPress={() => void enterAsGuest()} disabled={busy} style={styles.ghost}>
            <Text style={styles.ghostText}>先随便逛逛，不登录也能用</Text>
          </Pressable>
        )}

        {!binding && onTransferDevice && (
          <Pressable onPress={onTransferDevice} disabled={busy}>
            <Text style={styles.conn}>换了新手机？用旧设备授权这台设备</Text>
          </Pressable>
        )}

        <Pressable onPress={() => void testConnection()}>
          <Text style={styles.conn}>{conn ?? "点这里检查服务器连接"}</Text>
        </Pressable>

        <Text style={styles.legal}>
          登录即表示同意仅将邮箱用于账号登录与多设备同步；我们不发送营销邮件，也不会把邮箱提供给第三方。
        </Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  scroll: { padding: 24, paddingTop: 72, paddingBottom: 48 },
  brand: { alignItems: "center", marginBottom: 28 },
  mark: {
    width: 44,
    height: 44,
    borderRadius: 12,
    backgroundColor: theme.panelSoft,
    borderWidth: 1,
    borderColor: theme.border,
    marginBottom: 12,
  },
  brandName: { color: theme.text, fontSize: 28, fontWeight: "600", letterSpacing: 2 },
  tagline: { color: theme.textDim, fontSize: 13, marginTop: 8, textAlign: "center", lineHeight: 20 },
  card: {
    backgroundColor: theme.panel,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: theme.border,
    padding: 20,
  },
  label: { color: theme.textDim, fontSize: 12, marginBottom: 8 },
  input: {
    backgroundColor: theme.panelSoft,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: theme.border,
    color: theme.text,
    paddingHorizontal: 14,
    paddingVertical: 13,
    fontSize: 16,
  },
  codeInput: { letterSpacing: 8, fontSize: 20, textAlign: "center" },
  primary: {
    marginTop: 22,
    backgroundColor: theme.accent,
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: "center",
  },
  primaryDim: { opacity: 0.5 },
  primaryText: { color: "#fff", fontSize: 16, fontWeight: "600" },
  linkSmall: { color: theme.textDim, fontSize: 12, marginTop: 14, textAlign: "center" },
  linkDim: { opacity: 0.6 },
  devHint: { color: theme.warn, fontSize: 12, marginTop: 8 },
  error: { color: theme.bad, fontSize: 13, marginTop: 14, lineHeight: 19 },
  hint: { color: theme.ok, fontSize: 13, marginTop: 14, lineHeight: 19 },
  ghost: { marginTop: 18, alignItems: "center", paddingVertical: 10 },
  ghostText: { color: theme.textDim, fontSize: 14 },
  conn: { color: theme.textDim, fontSize: 11, textAlign: "center", marginTop: 18 },
  legal: { color: theme.textDim, fontSize: 11, lineHeight: 17, marginTop: 18, textAlign: "center" },
});
