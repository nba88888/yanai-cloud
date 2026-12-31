import React, { useCallback, useEffect, useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";

import { fitness } from "../api/client";
import type { Overview, WeeklyReview } from "../api/types";
import { colors, radius, spacing } from "../theme";
import { goalLabel, metricText, nutritionHint } from "../utils/format";
import { Btn, Card, Muted, Title } from "./ui";

export default function TodayScreen({
  refreshKey,
  onGoTrain,
  onGoDiet,
  onGoProfile,
}: {
  refreshKey: number;
  onGoTrain: () => void;
  onGoDiet: () => void;
  onGoProfile: () => void;
}) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [weekly, setWeekly] = useState<WeeklyReview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setOverview(await fitness.overview());
      setWeekly(await fitness.weekly());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const profile = overview?.profile ?? null;
  const target = overview?.today?.target;
  const totals = overview?.today?.totals;

  return (
    <ScrollView
      contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xl }}
      refreshControl={<RefreshControl refreshing={loading} onRefresh={load} tintColor={colors.strength} />}
    >
      <Text style={styles.hero}>今天</Text>
      <Muted>{profile ? `${goalLabel(profile.goal)} · 每周 ${profile.weekly_training_days} 练 · 目标体重 ${metricText(profile.target_weight_kg, "kg")}` : "先填写身体档案，教练才能给你算目标。"}</Muted>

      {!profile || !profile.consent_health ? (
        <Card style={{ marginTop: spacing.md }}>
          <Title>还差一步：授权健康数据</Title>
          <Muted>体重、体脂、训练和饮食都属于敏感数据，需要你在档案里明确授权后才保存。</Muted>
          <Btn text="去填写身体档案" onPress={onGoProfile} />
        </Card>
      ) : null}

      {target ? (
        <Card style={{ marginTop: spacing.md }}>
          <Title>今天的营养目标</Title>
          <View style={styles.numbers}>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{Math.round(target.kcal)}</Text>
              <Text style={styles.numLabel}>目标千卡</Text>
            </View>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{overview?.today ? Math.round(overview.today.remaining.kcal) : "—"}</Text>
              <Text style={styles.numLabel}>还可吃千卡</Text>
            </View>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{Math.round(target.protein_g)}</Text>
              <Text style={styles.numLabel}>蛋白目标 g</Text>
            </View>
          </View>
          <Muted>已记录 {totals ? Math.round(totals.kcal) : 0} 千卡 / 蛋白 {totals ? Math.round(totals.protein_g) : 0}g</Muted>
          <Text style={styles.hint}>
            {nutritionHint(
              overview?.today?.remaining.kcal ?? 0,
              overview?.today?.remaining.protein_g ?? 0,
              profile?.goal ?? "maintain",
            )}
          </Text>
          <Muted>{target.basis?.explain ?? ""}</Muted>
          <Btn text="记录一餐" tone="nutrition" onPress={onGoDiet} />
        </Card>
      ) : null}

      {weekly ? (
        <Card>
          <Title>本周复盘</Title>
          <Muted>
            {weekly.week_start} 至 {weekly.week_end}
          </Muted>
          <View style={styles.numbers}>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{weekly.training.sessions}</Text>
              <Text style={styles.numLabel}>训练次数</Text>
            </View>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{weekly.training.minutes}</Text>
              <Text style={styles.numLabel}>训练分钟</Text>
            </View>
            <View style={styles.numBox}>
              <Text style={styles.numBig}>{weekly.body.weight_change_kg === null ? "—" : weekly.body.weight_change_kg}</Text>
              <Text style={styles.numLabel}>体重变化 kg</Text>
            </View>
          </View>
          {weekly.advice.map((a) => (
            <Text key={a} style={styles.advice}>
              · {a}
            </Text>
          ))}
          <Btn text="去训练" onPress={onGoTrain} />
        </Card>
      ) : null}

      {error ? <Text style={styles.error}>{error}</Text> : null}
      {overview?.message ? <Muted>{overview.message}</Muted> : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  hero: { color: colors.text, fontSize: 26, fontWeight: "800", marginBottom: 6 },
  numbers: { flexDirection: "row", marginVertical: spacing.sm },
  numBox: { flex: 1, backgroundColor: colors.cardSoft, borderRadius: radius.sm, padding: spacing.sm, marginRight: 8 },
  numBig: { color: colors.strength, fontSize: 20, fontWeight: "800" },
  numLabel: { color: colors.muted, fontSize: 11, marginTop: 2 },
  hint: { color: colors.nutrition, fontSize: 14, lineHeight: 21, marginTop: spacing.sm },
  advice: { color: colors.text, fontSize: 14, lineHeight: 22, marginTop: 6 },
  error: { color: colors.danger, fontSize: 13, marginTop: spacing.sm },
});
