import React, { useCallback, useEffect, useState } from "react";
import { Alert, ScrollView, StyleSheet, Text, View } from "react-native";
import * as ImagePicker from "expo-image-picker";

import { fitness } from "../api/client";
import type { Exercise, Plan, SessionRow } from "../api/types";
import { colors, radius, spacing } from "../theme";
import { setSummary, videoAnalysisNote } from "../utils/format";
import { Btn, Card, Field, Muted, Pill, Title, styles as ui } from "./ui";

export default function TrainScreen({ refreshKey }: { refreshKey: number }) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [weekDays, setWeekDays] = useState(3);
  const [exercises, setExercises] = useState<Exercise[]>([]);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [sessionId, setSessionId] = useState<number | null>(null);
  const [currentTitle, setCurrentTitle] = useState<string>("");
  const [pickSlug, setPickSlug] = useState<string>("squat-barbell");
  const [weight, setWeight] = useState("");
  const [reps, setReps] = useState("10");
  const [advice, setAdvice] = useState<string | null>(null);
  const [videoPath, setVideoPath] = useState<string | null>(null);
  const [openSlug, setOpenSlug] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const active = await fitness.activePlan();
      setPlan(active.plan);
      const lib = await fitness.exercises();
      setExercises(lib.items);
      const list = await fitness.sessions();
      setSessions(list.items);
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const generate = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await fitness.createPlan(Math.max(1, Math.min(Number(weekDays) || 3, 6)));
      setPlan(created);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const startDay = async (dayIndex: number, title: string, duration: number) => {
    setBusy(true);
    setError(null);
    try {
      const res = await fitness.startSession({ day_index: dayIndex, title, duration_min: duration, rpe: 7 });
      setSessionId(res.id);
      setCurrentTitle(res.title);
      setAdvice(res.message);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const logSet = async () => {
    if (!sessionId) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fitness.addSet(sessionId, {
        exercise_slug: pickSlug,
        weight_kg: weight ? Number(weight) : undefined,
        reps: Number(reps) || 0,
      });
      setAdvice(`${res.exercise_name} 第 ${res.set_no} 组已记录。${res.advice.message}`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const recordVideo = async () => {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) {
      Alert.alert("需要相机权限", "拍摄训练视频需要相机与麦克风权限，你可以在系统设置里开启。");
      return;
    }
    const result = await ImagePicker.launchCameraAsync({
      mediaTypes: ImagePicker.MediaTypeOptions.Videos,
      videoMaxDuration: 60,
      quality: 0.7,
    });
    if (!result.canceled && result.assets?.[0]) {
      setVideoPath(result.assets[0].uri);
    }
  };

  const grouped = exercises.reduce<Record<string, Exercise[]>>((acc, e) => {
    const key = e.muscle_group.split("/")[0];
    acc[key] = acc[key] ?? [];
    acc[key].push(e);
    return acc;
  }, {});

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xl }}>
      <Card>
        <Title>我的训练计划</Title>
        {plan ? (
          <>
            <Muted>
              {plan.name} · 每周 {plan.days_per_week} 天
            </Muted>
            {plan.days.map((day) => (
              <View key={day.day_index} style={styles.dayBox}>
                <Text style={styles.dayTitle}>
                  第 {day.day_index} 天 · {day.title}
                </Text>
                <Text style={styles.dayFocus}>重点：{day.focus}</Text>
                {day.exercises.map((ex) => (
                  <Text key={ex.slug} style={styles.exLine}>
                    {ex.name} {ex.sets} 组 × {ex.reps} 次
                  </Text>
                ))}
                <Btn text="开始这一天的训练" onPress={() => startDay(day.day_index, day.title, 50)} />
              </View>
            ))}
          </>
        ) : (
          <Muted>还没有计划。按你的目标与每周训练天数，教练会排一份可直接执行的计划。</Muted>
        )}
        <Field label="每周训练天数（1-6）" value={String(weekDays)} onChangeText={(v) => setWeekDays(Number(v) || 3)} keyboardType="number-pad" />
        <Btn text={plan ? "重新生成计划" : "生成训练计划"} loading={busy} onPress={generate} />
      </Card>

      <Card>
        <Title>{sessionId ? `正在记录：${currentTitle}` : "逐组记录"}</Title>
        {sessionId ? (
          <>
            <Muted>选择动作、填重量和次数，每记一组都会给出下一次的递进建议。</Muted>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginVertical: spacing.sm }}>
              <View style={{ flexDirection: "row" }}>
                {exercises.slice(0, 12).map((e) => (
                  <Pill key={e.slug} text={e.name} active={pickSlug === e.slug} onPress={() => setPickSlug(e.slug)} />
                ))}
              </View>
            </ScrollView>
            <Field label="重量（公斤，自重可留空）" value={weight} onChangeText={setWeight} keyboardType="decimal-pad" placeholder="60" />
            <Field label="次数" value={reps} onChangeText={setReps} keyboardType="number-pad" placeholder="10" />
            <Btn text="记录这一组" loading={busy} onPress={logSet} />
            {advice ? <Text style={styles.advice}>{advice}</Text> : null}
          </>
        ) : (
          <Muted>先在上面点「开始这一天的训练」，就能逐组记录重量与次数。</Muted>
        )}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </Card>

      <Card>
        <Title>最近训练</Title>
        {sessions.length === 0 ? <Muted>还没有训练记录。</Muted> : null}
        {sessions.slice(0, 6).map((s) => (
          <Text key={s.id} style={styles.exLine}>
            {s.performed_at.slice(0, 10)} · {s.title} · {s.duration_min ?? "—"} 分钟
          </Text>
        ))}
      </Card>

      <Card>
        <Title>训练视频与动作自查</Title>
        <Muted>{videoAnalysisNote()}</Muted>
        <Btn text="拍摄训练视频" tone="nutrition" onPress={recordVideo} />
        {videoPath ? (
          <Text style={styles.advice}>已录制，保存在本机：{videoPath}
            {"\n"}回看时对照下面的动作要点与常见错误逐项检查。
          </Text>
        ) : null}
      </Card>

      <Card>
        <Title>动作库</Title>
        <Muted>点开动作看要点与常见错误。全部为自有整理内容，不依赖外部付费素材。</Muted>
        {Object.keys(grouped).map((group) => (
          <View key={group} style={{ marginTop: spacing.sm }}>
            <Text style={styles.groupTitle}>{group}</Text>
            {grouped[group].map((e) => (
              <View key={e.slug} style={styles.exRow}>
                <Text style={styles.exLine} onPress={() => setOpenSlug(openSlug === e.slug ? null : e.slug)}>
                  {e.name}（{e.equipment} · 难度 {e.difficulty}）
                </Text>
                {openSlug === e.slug ? (
                  <View style={styles.exDetail}>
                    <Text style={ui.muted}>要点：{e.instructions}</Text>
                    {e.common_mistakes ? <Text style={styles.mistake}>常见错误：{e.common_mistakes}</Text> : null}
                    <Text style={styles.exLineSmall}>
                      示例记录：{setSummary(60, 10)}（仅供格式参考，实际按你的重量记录）
                    </Text>
                  </View>
                ) : null}
              </View>
            ))}
          </View>
        ))}
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  dayBox: { borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm, marginTop: spacing.sm },
  dayTitle: { color: colors.text, fontSize: 15, fontWeight: "700" },
  dayFocus: { color: colors.muted, fontSize: 12, marginBottom: 4 },
  exLine: { color: colors.text, fontSize: 14, lineHeight: 22 },
  exLineSmall: { color: colors.muted, fontSize: 12, marginTop: 4 },
  groupTitle: { color: colors.strength, fontSize: 13, fontWeight: "700", marginBottom: 4 },
  exRow: { borderBottomWidth: 1, borderBottomColor: colors.border, paddingVertical: 6 },
  exDetail: { backgroundColor: colors.cardSoft, borderRadius: radius.sm, padding: spacing.sm, marginTop: 4 },
  mistake: { color: colors.warning, fontSize: 12, marginTop: 4, lineHeight: 18 },
  advice: { color: colors.nutrition, fontSize: 13, lineHeight: 20, marginTop: spacing.sm },
  error: { color: colors.danger, fontSize: 13, lineHeight: 19, marginTop: spacing.sm },
});
