import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import QRCode from "react-native-qrcode-svg";

import { api } from "../api/client";
import type { TransferTicket, User } from "../api/types";
import { ApiError } from "../api/client";
import { CLAIM_POLL_INTERVAL_MS, countdownText, transferFailureText } from "../auth/transfer";
import { theme } from "../theme";

type Props = {
  onCancel: () => void;
  onClaimed: (user: User) => void;
};

type Phase = "requesting" | "ready" | "claimed" | "error";

/**
 * 新设备：生成一次性二维码与口令，等旧设备批准后自动认领原身份。
 * 全程不需要邮箱密码，也不新建账号——认领成功后 user_id 和旧设备一致。
 */
export function TransferNewDeviceScreen({ onCancel, onClaimed }: Props) {
  const [phase, setPhase] = useState<Phase>("requesting");
  const [ticket, setTicket] = useState<TransferTicket | null>(null);
  const [remaining, setRemaining] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);
  const alive = useRef(true);

  const stop = useCallback(() => {
    if (timer.current) clearInterval(timer.current);
    if (poll.current) clearInterval(poll.current);
    timer.current = null;
    poll.current = null;
  }, []);

  const startClaimPolling = useCallback(
    (current: TransferTicket) => {
      if (poll.current) clearInterval(poll.current);
      poll.current = setInterval(async () => {
        if (!alive.current) return;
        try {
          const auth = await api.transferClaim(current.code, current.claim_token);
          if (!alive.current) return;
          stop();
          setPhase("claimed");
          onClaimed(auth.user);
        } catch (err) {
          // 409 = 旧设备还没批准，继续等；其他错误（过期/口令作废/网络）要明确告诉用户
          if (err instanceof ApiError && err.status === 409) return;
          const failure = transferFailureText(err instanceof ApiError ? err.status : 0, err instanceof ApiError ? err.message : null);
          if (!alive.current) return;
          setMessage(failure.message);
          setExpired(failure.expired);
          setPhase("error");
          stop();
        }
      }, CLAIM_POLL_INTERVAL_MS);
    },
    [onClaimed, stop],
  );

  const start = useCallback(async () => {
    stop();
    setPhase("requesting");
    setMessage(null);
    setExpired(false);
    setTicket(null);
    try {
      const next = await api.transferRequest("新设备");
      if (!alive.current) return;
      setTicket(next);
      setRemaining(next.expires_in);
      setPhase("ready");
      startClaimPolling(next);
      timer.current = setInterval(() => {
        setRemaining((prev) => {
          const left = prev - 1;
          if (left <= 0) {
            stop();
            setExpired(true);
            setMessage("口令已过期，旧设备已经无法批准了。请重新生成二维码。");
            setPhase("error");
            return 0;
          }
          return left;
        });
      }, 1000);
    } catch (err) {
      if (!alive.current) return;
      const failure = transferFailureText(err instanceof ApiError ? err.status : 0, err instanceof ApiError ? err.message : null);
      setMessage(failure.message);
      setPhase("error");
    }
  }, [startClaimPolling, stop]);

  useEffect(() => {
    alive.current = true;
    void start();
    return () => {
      alive.current = false;
      stop();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Text style={styles.title}>用旧设备授权这台新设备</Text>
      <Text style={styles.body}>
        打开旧手机上的盐AI，点「授权新设备」，扫描下面的二维码。批准后这台设备自动登录，聊天、记忆和文件都在同一个身份下。
      </Text>

      {phase === "requesting" && (
        <View style={styles.center}>
          <ActivityIndicator color={theme.accent} />
          <Text style={styles.dim}>正在生成一次性口令…</Text>
        </View>
      )}

      {phase === "ready" && ticket && (
        <View style={styles.card}>
          <View style={styles.qrBox}>
            <QRCode value={ticket.qr_payload} size={188} backgroundColor="#fff" color="#101018" />
          </View>
          <Text style={styles.code}>{ticket.code}</Text>
          <Text style={styles.dim}>旧设备也可以直接输入这串口令</Text>
          <Text style={styles.countdown}>{countdownText(remaining)}</Text>
          <View style={styles.waitRow}>
            <ActivityIndicator color={theme.accent} size="small" />
            <Text style={styles.dim}> 等待旧设备批准…</Text>
          </View>
        </View>
      )}

      {phase === "error" && (
        <View style={styles.card}>
          <Text style={styles.errorTitle}>{expired ? "这次授权已失效" : "没有成功"}</Text>
          <Text style={styles.body}>{message ?? "请稍后重试"}</Text>
          <Pressable style={styles.button} onPress={() => void start()}>
            <Text style={styles.buttonText}>重新生成二维码</Text>
          </Pressable>
        </View>
      )}

      {phase === "claimed" && (
        <View style={styles.card}>
          <Text style={styles.okTitle}>已连上原身份</Text>
          <Text style={styles.body}>聊天、记忆和文件都和旧设备一致，可以直接继续用。</Text>
        </View>
      )}

      <Pressable onPress={onCancel} disabled={phase === "claimed"}>
        <Text style={styles.link}>取消，先用一个全新身份</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 24, paddingBottom: 48, backgroundColor: theme.bg, flexGrow: 1 },
  title: { color: theme.text, fontSize: 21, fontWeight: "600", marginBottom: 10 },
  body: { color: theme.textDim, fontSize: 14, lineHeight: 22, marginBottom: 16 },
  center: { alignItems: "center", marginVertical: 32 },
  card: { backgroundColor: theme.panel, borderRadius: 18, padding: 20, alignItems: "center", marginBottom: 18 },
  qrBox: { backgroundColor: "#fff", padding: 12, borderRadius: 14, marginBottom: 14 },
  code: { color: theme.text, fontSize: 26, fontWeight: "700", letterSpacing: 4, marginBottom: 6 },
  dim: { color: theme.textDim, fontSize: 12 },
  countdown: { color: theme.accent, fontSize: 13, marginTop: 12 },
  waitRow: { flexDirection: "row", alignItems: "center", marginTop: 14 },
  errorTitle: { color: theme.text, fontSize: 17, fontWeight: "600", marginBottom: 8 },
  okTitle: { color: theme.accent, fontSize: 17, fontWeight: "600", marginBottom: 8 },
  button: { marginTop: 14, backgroundColor: theme.accent, borderRadius: 12, paddingHorizontal: 26, paddingVertical: 12 },
  buttonText: { color: "#fff", fontSize: 15, fontWeight: "600" },
  link: { color: theme.textDim, fontSize: 13, textAlign: "center", marginTop: 8 },
});
