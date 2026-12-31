import React, { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { CameraView, useCameraPermissions } from "expo-camera";

import { api, ApiError } from "../api/client";
import type { TransferPreview } from "../api/types";
import {
  countdownText,
  normalizeTransferCode,
  parseTransferPayload,
  transferCodeProblem,
  transferFailureText,
} from "../auth/transfer";
import { theme } from "../theme";

type Props = {
  onBack: () => void;
  /** 批准成功后回到聊天页（旧设备身份不变，只是多了一台设备） */
  onApproved: (deviceName: string) => void;
};

type Mode = "scan" | "manual" | "preview" | "approved" | "error";

/**
 * 旧设备：扫码或手输口令 → 显示"是哪台设备在申请" → 用户明确点批准才算授权。
 * 审批前后都能取消；过期、重复使用、网络失败都有明确中文提示。
 */
export function TransferApproveScreen({ onBack, onApproved }: Props) {
  const [permission, requestPermission] = useCameraPermissions();
  const [mode, setMode] = useState<Mode>("scan");
  const [code, setCode] = useState("");
  const [input, setInput] = useState("");
  const [preview, setPreview] = useState<TransferPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [scanned, setScanned] = useState(false);

  const loadPreview = useCallback(async (raw: string) => {
    const normalized = normalizeTransferCode(raw);
    const problem = transferCodeProblem(raw);
    if (problem || !normalized) {
      setMessage(problem ?? "口令格式不正确");
      setMode("error");
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const data = await api.transferPreview(normalized);
      setPreview(data);
      setCode(normalized);
      setMode("preview");
    } catch (err) {
      const failure = transferFailureText(err instanceof ApiError ? err.status : 0, err instanceof ApiError ? err.message : null);
      setMessage(failure.message);
      setMode("error");
    } finally {
      setBusy(false);
    }
  }, []);

  const approve = useCallback(async () => {
    setBusy(true);
    try {
      const result = await api.transferApprove(code);
      setBusy(false);
      setMode("approved");
      setMessage(result.message);
      onApproved(result.device_name);
    } catch (err) {
      setBusy(false);
      const failure = transferFailureText(err instanceof ApiError ? err.status : 0, err instanceof ApiError ? err.message : null);
      setMessage(failure.message);
      setMode("error");
    }
  }, [code, onApproved]);

  const reset = useCallback(() => {
    setMode("scan");
    setCode("");
    setInput("");
    setPreview(null);
    setMessage(null);
    setScanned(false);
  }, []);

  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Text style={styles.title}>授权新设备</Text>
      <Text style={styles.body}>
        只有你本人确认后，新设备才能用上你的身份。授权前请确认页面显示的设备就是你正在使用的那台。
      </Text>

      {busy && (
        <View style={styles.center}>
          <ActivityIndicator color={theme.accent} />
        </View>
      )}

      {mode === "scan" && !busy && (
        <View style={styles.card}>
          {!permission ? (
            <Text style={styles.dim}>正在检查相机权限…</Text>
          ) : permission.granted ? (
            <>
              <View style={styles.cameraBox}>
                <CameraView
                  style={StyleSheet.absoluteFill}
                  facing="back"
                  barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
                  onBarcodeScanned={({ data }) => {
                    if (scanned) return;
                    const parsed = parseTransferPayload(data);
                    if (!parsed) return;
                    setScanned(true);
                    void loadPreview(parsed);
                  }}
                />
              </View>
              <Text style={styles.dim}>把新设备上的二维码对准取景框</Text>
            </>
          ) : (
            <>
              <Text style={styles.body}>没有相机权限也能授权：直接输入新设备显示的 8 位口令。</Text>
              {permission.canAskAgain && (
                <Pressable style={styles.button} onPress={() => void requestPermission()}>
                  <Text style={styles.buttonText}>允许使用相机</Text>
                </Pressable>
              )}
            </>
          )}
          <Pressable onPress={() => setMode("manual")}>
            <Text style={styles.link}>改为手动输入口令</Text>
          </Pressable>
        </View>
      )}

      {mode === "manual" && !busy && (
        <View style={styles.card}>
          <TextInput
            style={styles.input}
            value={input}
            onChangeText={setInput}
            placeholder="例如 ABCD-EFGH"
            placeholderTextColor={theme.textDim}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={12}
          />
          <Pressable style={styles.button} onPress={() => void loadPreview(input)}>
            <Text style={styles.buttonText}>查看申请设备</Text>
          </Pressable>
          <Pressable onPress={reset}>
            <Text style={styles.link}>返回扫码</Text>
          </Pressable>
        </View>
      )}

      {mode === "preview" && preview && !busy && (
        <View style={styles.card}>
          <Text style={styles.dim}>申请使用你身份的设备</Text>
          <Text style={styles.deviceName}>{preview.device_name}</Text>
          <Text style={styles.dim}>平台：{preview.platform}　{countdownText(preview.remaining_seconds)}</Text>
          <Text style={styles.warn}>如果这不是你的设备，请立刻点“拒绝”。</Text>
          <Pressable style={styles.approveButton} onPress={() => void approve()}>
            <Text style={styles.buttonText}>确认批准这台设备</Text>
          </Pressable>
          <Pressable onPress={reset}>
            <Text style={styles.link}>拒绝并返回</Text>
          </Pressable>
        </View>
      )}

      {mode === "approved" && (
        <View style={styles.card}>
          <Text style={styles.okTitle}>已授权</Text>
          <Text style={styles.body}>{message ?? "新设备已经可以用同一身份登录。"}</Text>
          <Pressable onPress={reset}>
            <Text style={styles.link}>再授权一台设备</Text>
          </Pressable>
        </View>
      )}

      {mode === "error" && (
        <View style={styles.card}>
          <Text style={styles.errorTitle}>没有完成授权</Text>
          <Text style={styles.body}>{message ?? "请稍后重试"}</Text>
          <Pressable style={styles.button} onPress={reset}>
            <Text style={styles.buttonText}>重新开始</Text>
          </Pressable>
        </View>
      )}

      <Pressable onPress={onBack}>
        <Text style={styles.link}>返回</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 24, paddingBottom: 48, backgroundColor: theme.bg, flexGrow: 1 },
  title: { color: theme.text, fontSize: 21, fontWeight: "600", marginBottom: 10 },
  body: { color: theme.textDim, fontSize: 14, lineHeight: 22, marginBottom: 14 },
  center: { alignItems: "center", marginVertical: 20 },
  card: { backgroundColor: theme.panel, borderRadius: 18, padding: 18, marginBottom: 16 },
  cameraBox: { height: 240, borderRadius: 14, overflow: "hidden", marginBottom: 12, backgroundColor: "#000" },
  dim: { color: theme.textDim, fontSize: 12, marginBottom: 6 },
  deviceName: { color: theme.text, fontSize: 19, fontWeight: "600", marginVertical: 6 },
  warn: { color: "#f0b429", fontSize: 13, marginTop: 10 },
  input: {
    backgroundColor: theme.bg,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: theme.border,
    color: theme.text,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 20,
    letterSpacing: 3,
    marginBottom: 4,
  },
  button: { marginTop: 14, backgroundColor: theme.accent, borderRadius: 12, paddingVertical: 12, alignItems: "center" },
  approveButton: {
    marginTop: 16,
    backgroundColor: theme.accent,
    borderRadius: 12,
    paddingVertical: 13,
    alignItems: "center",
  },
  buttonText: { color: "#fff", fontSize: 15, fontWeight: "600" },
  link: { color: theme.textDim, fontSize: 13, textAlign: "center", marginTop: 14 },
  okTitle: { color: theme.accent, fontSize: 17, fontWeight: "600", marginBottom: 8 },
  errorTitle: { color: theme.text, fontSize: 17, fontWeight: "600", marginBottom: 8 },
});
