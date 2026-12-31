import React, { useEffect, useState } from "react";
import { Alert, ScrollView, Share, StyleSheet, Switch, Text, View } from "react-native";

import { ApiError, auth, fitness } from "../api/client";
import type { Athlete, FitnessProfile, ShareToken } from "../api/types";
import { colors, spacing } from "../theme";
import { consentSummary, deleteConfirmPhrase } from "../utils/format";
import { Btn, Card, Field, Muted, Pill, Title, styles as ui } from "./ui";

const GOALS: Array<{ key: FitnessProfile["goal"]; label: string }> = [
  { key: "lose_fat", label: "减脂" },
  { key: "maintain", label: "维持" },
  { key: "build_muscle", label: "增肌" },
];
const ACTIVITIES: Array<{ key: FitnessProfile["activity_level"]; label: string }> = [
  { key: "sedentary", label: "久坐" },
  { key: "light", label: "轻度" },
  { key: "moderate", label: "中等" },
  { key: "high", label: "高强度" },
];
const SEXES: Array<{ key: FitnessProfile["sex"]; label: string }> = [
  { key: "male", label: "男" },
  { key: "female", label: "女" },
  { key: "other", label: "不填" },
];

export default function ProfileScreen({ athlete, onLogout }: { athlete: Athlete; onLogout: () => void }) {
  const [profile, setProfile] = useState<FitnessProfile | null>(null);
  const [consent, setConsent] = useState(false);
  const [height, setHeight] = useState("");
  const [year, setYear] = useState("");
  const [targetWeight, setTargetWeight] = useState("");
  const [days, setDays] = useState("3");
  const [goal, setGoal] = useState<FitnessProfile["goal"]>("maintain");
  const [sex, setSex] = useState<FitnessProfile["sex"]>("other");
  const [activity, setActivity] = useState<FitnessProfile["activity_level"]>("light");
  const [tokens, setTokens] = useState<ShareToken[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const apply = (p: FitnessProfile | null) => {
    setProfile(p);
    if (!p) return;
    setConsent(p.consent_health);
    setHeight(p.height_cm ? String(p.height_cm) : "");
    setYear(p.birth_year ? String(p.birth_year) : "");
    setTargetWeight(p.target_weight_kg ? String(p.target_weight_kg) : "");
    setDays(String(p.weekly_training_days ?? 3));
    setGoal(p.goal);
    setSex(p.sex);
    setActivity(p.activity_level);
  };

  const load = async () => {
    try {
      const res = await fitness.getProfile();
      apply(res.profile);
      const t = await fitness.shareTokens();
      setTokens(t.items);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const save = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fitness.saveProfile({
        consent_health: consent,
        height_cm: height ? Number(height) : undefined,
        birth_year: year ? Number(year) : undefined,
        target_weight_kg: targetWeight ? Number(targetWeight) : undefined,
        weekly_training_days: Number(days) || 3,
        goal,
        sex,
        activity_level: activity,
      });
      apply(res.profile);
      setMessage(consent ? "档案已保存，AI 教练会按这些信息算训练与营养目标。" : "档案已保存，但未授权健康数据，训练与饮食记录不会保存。");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const exportJson = async () => {
    try {
      const bundle = await fitness.exportData();
      await Share.share({ message: JSON.stringify(bundle, null, 2), title: "YAN FITNESS 数据导出" });
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const removeAll = () => {
    Alert.alert("删除全部健身与饮食数据？", "删除后无法恢复；盐AI 账号与其他数据不受影响。", [
      { text: "取消", style: "cancel" },
      {
        text: "确认删除",
        style: "destructive",
        onPress: async () => {
          try {
            const res = await fitness.deleteAll(deleteConfirmPhrase());
            setMessage(res.message);
            apply(null);
            setConsent(false);
          } catch (err) {
            setError((err as Error).message);
          }
        },
      },
    ]);
  };

  const issueToken = async () => {
    try {
      const res = await fitness.createShareToken("YAN AI 只读共享");
      setMessage(`已生成只读令牌：${res.token}\n把它填到 YAN AI 的健身数据连接里即可读取汇总，随时可撤销。`);
      void load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xl }}>
      <Card>
        <Title>账号</Title>
        <Muted>{athlete.email ?? "匿名访客"}（ID {athlete.id}）</Muted>
        <Muted>健身与饮食共用这一个账号；用同一邮箱在另一台手机登录即可看到同样数据。</Muted>
        <Btn text="退出登录" tone="ghost" onPress={async () => { await auth.logout(); onLogout(); }} />
      </Card>

      <Card>
        <Title>身体档案</Title>
        <Muted>{consentSummary(consent)}</Muted>
        <View style={styles.switchRow}>
          <Text style={styles.switchText}>授权保存健康数据</Text>
          <Switch
            value={consent}
            onValueChange={setConsent}
            trackColor={{ true: colors.nutrition, false: colors.border }}
            thumbColor={colors.text}
          />
        </View>

        <Text style={ui.label}>目标</Text>
        <View style={styles.row}>
          {GOALS.map((g) => (
            <Pill key={g.key} text={g.label} active={goal === g.key} onPress={() => setGoal(g.key)} />
          ))}
        </View>

        <Text style={ui.label}>性别（用于基础代谢计算）</Text>
        <View style={styles.row}>
          {SEXES.map((s) => (
            <Pill key={s.key} text={s.label} active={sex === s.key} onPress={() => setSex(s.key)} />
          ))}
        </View>

        <Text style={ui.label}>日常活动量</Text>
        <View style={styles.row}>
          {ACTIVITIES.map((a) => (
            <Pill key={a.key} text={a.label} active={activity === a.key} onPress={() => setActivity(a.key)} />
          ))}
        </View>

        <Field label="身高（厘米）" value={height} onChangeText={setHeight} keyboardType="decimal-pad" placeholder="175" />
        <Field label="出生年份" value={year} onChangeText={setYear} keyboardType="number-pad" placeholder="1990" />
        <Field label="目标体重（公斤）" value={targetWeight} onChangeText={setTargetWeight} keyboardType="decimal-pad" placeholder="72" />
        <Field label="每周计划训练天数" value={days} onChangeText={setDays} keyboardType="number-pad" placeholder="3" />

        <Btn text="保存档案" loading={busy} onPress={save} />
        {message ? <Text style={styles.message}>{message}</Text> : null}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </Card>

      <Card>
        <Title>数据与隐私</Title>
        <Muted>你的体重、体脂、围度、训练和饮食记录都保存在你自己的账号下；可以导出成 JSON，也可以一键删除。</Muted>
        <Btn text="导出我的全部数据" tone="nutrition" onPress={exportJson} />
        <Btn text="删除全部健身与饮食数据" tone="danger" onPress={removeAll} />
      </Card>

      <Card>
        <Title>与盐AI 互通（可选）</Title>
        <Muted>默认不共享。签发只读令牌后，盐AI 只能读取你的汇总数据（目标、体重趋势、近 7 天训练与营养），不能修改或删除。撤销后立即失效。</Muted>
        <Btn text="生成只读令牌" tone="nutrition" onPress={issueToken} />
        {tokens.map((t) => (
          <View key={t.id} style={styles.tokenRow}>
            <View style={{ flex: 1 }}>
              <Text style={styles.switchText}>{t.label}</Text>
              <Text style={styles.tokenMeta}>
                {t.revoked ? "已撤销" : t.last_used_at ? "盐AI 已读取过" : "尚未被读取"}
              </Text>
            </View>
            {t.revoked ? null : (
              <Btn text="撤销" tone="ghost" onPress={async () => { await fitness.revokeShareToken(t.id); void load(); }} />
            )}
          </View>
        ))}
      </Card>

      <Card>
        <Title>关于</Title>
        <Muted>YAN FITNESS 是独立应用，同时可接入 YAN AI 主平台。当前版本全部功能免费，支付与订阅保持关闭。</Muted>
        <Muted>训练与营养建议仅作健身参考，不构成医疗建议；有伤病请先咨询医生。</Muted>
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", flexWrap: "wrap", marginBottom: spacing.sm },
  switchRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginVertical: spacing.sm },
  switchText: { color: colors.text, fontSize: 15 },
  message: { color: colors.nutrition, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
  error: { color: colors.danger, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
  tokenRow: { flexDirection: "row", alignItems: "center", borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm, marginTop: spacing.sm },
  tokenMeta: { color: colors.muted, fontSize: 12, marginTop: 2 },
});
