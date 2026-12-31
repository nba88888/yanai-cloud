import React, { useCallback, useEffect, useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { fitness } from "../api/client";
import type { Measurement, WeeklyReview } from "../api/types";
import { colors, radius, spacing } from "../theme";
import { metricText, parseWeight } from "../utils/format";
import { Btn, Card, Field, Muted, Title } from "./ui";

export default function ProgressScreen({ refreshKey, onSaved }: { refreshKey: number; onSaved: () => void }) {
  const [items, setItems] = useState<Measurement[]>([]);
  const [weekly, setWeekly] = useState<WeeklyReview | null>(null);
  const [weight, setWeight] = useState("");
  const [bodyFat, setBodyFat] = useState("");
  const [waist, setWaist] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await fitness.measurements();
      setItems(res.items);
      setWeekly(await fitness.weekly());
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const save = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const parsed = weight ? parseWeight(weight) : null;
      if (parsed && !parsed.ok) throw new Error(parsed.message);
      if (!parsed && !bodyFat && !waist) throw new Error("至少填写体重、体脂或腰围中的一项");
      await fitness.addMeasurement({
        weight_kg: parsed && parsed.ok ? parsed.value : undefined,
        body_fat_pct: bodyFat ? Number(bodyFat) : undefined,
        waist_cm: waist ? Number(waist) : undefined,
        note: note || undefined,
      });
      setMessage("已记录，趋势已更新。");
      setWeight("");
      setBodyFat("");
      setWaist("");
      setNote("");
      await load();
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const weightPoints = items.filter((i) => i.weight_kg !== null).slice(0, 14).reverse();
  const maxW = Math.max(...weightPoints.map((p) => Number(p.weight_kg)), 1);
  const minW = Math.min(...weightPoints.map((p) => Number(p.weight_kg)), maxW);
  const span = Math.max(maxW - minW, 1);

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xl }}>
      <Card>
        <Title>记录身体变化</Title>
        <Muted>体重建议同一时间称（早上空腹），围度用同一位置测量，趋势才准。</Muted>
        <Field label="体重（公斤）" value={weight} onChangeText={setWeight} keyboardType="decimal-pad" placeholder="80.5" />
        <Field label="体脂率（%，可留空）" value={bodyFat} onChangeText={setBodyFat} keyboardType="decimal-pad" placeholder="22" />
        <Field label="腰围（厘米，可留空）" value={waist} onChangeText={setWaist} keyboardType="decimal-pad" placeholder="86" />
        <Field label="备注（可留空）" value={note} onChangeText={setNote} placeholder="今天状态不错" />
        <Btn text="保存记录" loading={busy} onPress={save} />
        {message ? <Text style={styles.message}>{message}</Text> : null}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </Card>

      {weightPoints.length >= 2 ? (
        <Card>
          <Title>体重趋势（最近 {weightPoints.length} 次）</Title>
          <View style={styles.chart}>
            {weightPoints.map((p) => (
              <View key={p.id} style={styles.barWrap}>
                <View style={[styles.bar, { height: 8 + ((Number(p.weight_kg) - minW) / span) * 90 }]} />
                <Text style={styles.barLabel}>{Number(p.weight_kg)}</Text>
              </View>
            ))}
          </View>
          <Muted>最低 {minW}kg · 最高 {maxW}kg</Muted>
        </Card>
      ) : null}

      <Card>
        <Title>历史记录</Title>
        {items.length === 0 ? <Muted>还没有记录。</Muted> : null}
        {items.map((m) => (
          <Text key={m.id} style={styles.line}>
            {m.measured_at} · 体重 {metricText(m.weight_kg, "kg")} · 体脂 {metricText(m.body_fat_pct, "%")} · 腰围{" "}
            {metricText(m.waist_cm, "cm")}
            {m.note ? ` · ${m.note}` : ""}
          </Text>
        ))}
      </Card>

      {weekly ? (
        <Card>
          <Title>本周</Title>
          <Muted>
            {weekly.week_start} 至 {weekly.week_end} · 训练 {weekly.training.sessions} 次 / {weekly.training.minutes} 分钟 · 总容量{" "}
            {weekly.training.volume_kg}kg
          </Muted>
          <Muted>
            饮食记录 {weekly.nutrition.days_logged} 天
            {weekly.nutrition.avg_deviation_kcal === null
              ? ""
              : ` · 平均热量偏差 ${weekly.nutrition.avg_deviation_kcal > 0 ? "+" : ""}${weekly.nutrition.avg_deviation_kcal} 千卡`}
          </Muted>
          {weekly.advice.map((a) => (
            <Text key={a} style={styles.advice}>
              · {a}
            </Text>
          ))}
        </Card>
      ) : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  chart: { flexDirection: "row", alignItems: "flex-end", height: 120, marginVertical: spacing.sm },
  barWrap: { flex: 1, alignItems: "center", justifyContent: "flex-end" },
  bar: { width: 12, backgroundColor: colors.strength, borderRadius: 4 },
  barLabel: { color: colors.muted, fontSize: 9, marginTop: 4 },
  line: { color: colors.text, fontSize: 13, lineHeight: 22 },
  advice: { color: colors.text, fontSize: 14, lineHeight: 22, marginTop: 4 },
  message: { color: colors.nutrition, fontSize: 13, marginTop: spacing.sm },
  error: { color: colors.danger, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
});
