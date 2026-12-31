import React, { useCallback, useEffect, useState } from "react";
import { Alert, ScrollView, StyleSheet, Text, View } from "react-native";
import * as ImagePicker from "expo-image-picker";

import { fitness } from "../api/client";
import type { CapabilityReport, DayNutrition, Food } from "../api/types";
import { colors, radius, spacing } from "../theme";
import { MEAL_LABELS, parseGrams, recognizeSummary } from "../utils/format";
import { Btn, Card, Field, Muted, Pill, Title, styles as ui } from "./ui";

type Pick = { slug: string; name: string; grams: string };

export default function DietScreen({ refreshKey, onSaved }: { refreshKey: number; onSaved: () => void }) {
  const [nutrition, setNutrition] = useState<DayNutrition | null>(null);
  const [foods, setFoods] = useState<Food[]>([]);
  const [filter, setFilter] = useState("");
  const [picks, setPicks] = useState<Pick[]>([]);
  const [mealType, setMealType] = useState<keyof typeof MEAL_LABELS>("lunch");
  const [photo, setPhoto] = useState<string | null>(null);
  const [estimate, setEstimate] = useState<{ kcal: number; protein_g: number; carbs_g: number; fat_g: number } | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const [manualTitle, setManualTitle] = useState("");
  const [manualKcal, setManualKcal] = useState("");
  const [manualProtein, setManualProtein] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [caps, setCaps] = useState<CapabilityReport | null>(null);
  const [recognizing, setRecognizing] = useState(false);

  const load = useCallback(async () => {
    try {
      setNutrition(await fitness.nutrition());
      const res = await fitness.foods();
      setFoods(res.items);
      try {
        setCaps(await fitness.capabilities());
      } catch {
        setCaps(null);
      }
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const addPick = (food: Food) => {
    if (picks.some((p) => p.slug === food.slug)) return;
    setPicks([...picks, { slug: food.slug, name: food.name, grams: "100" }]);
    setEstimate(null);
  };

  const updateGrams = (slug: string, grams: string) => {
    setPicks(picks.map((p) => (p.slug === slug ? { ...p, grams } : p)));
    setEstimate(null);
  };

  const runEstimate = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const items = picks.map((p) => {
        const parsed = parseGrams(p.grams);
        if (!parsed.ok) throw new Error(`${p.name}：${parsed.message}`);
        return { slug: p.slug, grams: parsed.value };
      });
      if (!items.length) throw new Error("先选择至少一种食物");
      const res = await fitness.estimate(items);
      setEstimate(res.totals);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveMeal = async () => {
    if (!estimate) {
      setError("先点「估算这一餐」算出营养再保存。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const title = picks.map((p) => `${p.name}${p.grams}g`).join(" + ");
      const res = await fitness.addMeal({
        meal_type: mealType,
        source: photo ? "photo" : "manual",
        title,
        kcal: estimate.kcal,
        protein_g: estimate.protein_g,
        carbs_g: estimate.carbs_g,
        fat_g: estimate.fat_g,
        items: picks.map((p) => ({ slug: p.slug, grams: Number(p.grams) })),
        note: photo ? "已附餐食照片，营养按所选食物与份量估算" : undefined,
      });
      setMessage(`已记录${MEAL_LABELS[mealType]}：${Math.round(res.totals.kcal)} 千卡（今天）。`);
      setPicks([]);
      setEstimate(null);
      setPhoto(null);
      await load();
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveManual = async () => {
    setBusy(true);
    setError(null);
    try {
      const kcal = Number(manualKcal);
      if (!manualTitle.trim()) throw new Error("请填写这一餐的名称");
      if (!kcal || kcal <= 0 || kcal > 5000) throw new Error("热量需在 1-5000 千卡之间");
      await fitness.addMeal({
        meal_type: mealType,
        source: "manual",
        title: manualTitle.trim(),
        kcal,
        protein_g: Number(manualProtein) || 0,
      });
      setMessage("已手动记录这一餐。");
      setManualTitle("");
      setManualKcal("");
      setManualProtein("");
      await load();
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const takePhoto = async () => {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) {
      Alert.alert("需要相机权限", "拍餐食照片需要相机权限，可在系统设置里开启。");
      return;
    }
    const result = await ImagePicker.launchCameraAsync({ quality: 0.6 });
    if (!result.canceled && result.assets?.[0]) {
      setPhoto(result.assets[0].uri);
      setMessage("照片已拍好。请在下面勾选照片里的食物并填写大致份量，系统会按内置食物库计算营养。");
    }
  };

  /** 真实 AI 识别：调用后端视觉模型拿候选；未配置模型时如实提示，绝不用手动挑选冒充识别。 */
  const recognize = async () => {
    if (!photo) {
      setError("先拍一张餐食照片，再做识别。");
      return;
    }
    setRecognizing(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fitness.recognizeMeal({ uri: photo });
      const matched = res.items.filter((item) => item.slug);
      const unmatched = res.items.filter((item) => !item.slug).map((item) => item.name);
      const next: Pick[] = matched
        .filter((item) => !picks.some((p) => p.slug === item.slug))
        .map((item) => ({
          slug: item.slug as string,
          name: item.matched_name ?? item.name,
          grams: String(Math.round(item.grams ?? 100)),
        }));
      setPicks([...picks, ...next]);
      setEstimate(null);
      setMessage(recognizeSummary(res.items.length, next.length, unmatched));
    } catch (err) {
      const e = err as Error & { status?: number };
      setError(
        e.status === 503
          ? `${e.message}（当前服务端未启用 AI 识别，手动选择食物同样可以得到准确估算。）`
          : e.message,
      );
    } finally {
      setRecognizing(false);
    }
  };

  const shown = foods.filter((f) => !filter || f.name.includes(filter));
  const target = nutrition?.target;
  const totals = nutrition?.totals;

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xl }}>
      <Card>
        <Title>今日营养</Title>
        {target && totals ? (
          <>
            <View style={styles.numbers}>
              <View style={styles.numBox}>
                <Text style={styles.numBig}>{Math.round(totals.kcal)}</Text>
                <Text style={styles.numLabel}>已摄入千卡</Text>
              </View>
              <View style={styles.numBox}>
                <Text style={styles.numBig}>{Math.round(target.kcal)}</Text>
                <Text style={styles.numLabel}>目标千卡</Text>
              </View>
              <View style={styles.numBox}>
                <Text style={styles.numBig}>{Math.round(nutrition?.remaining.kcal ?? 0)}</Text>
                <Text style={styles.numLabel}>剩余千卡</Text>
              </View>
            </View>
            <Muted>
              蛋白 {Math.round(totals.protein_g)}/{Math.round(target.protein_g)}g · 碳水 {Math.round(totals.carbs_g)}/
              {Math.round(target.carbs_g)}g · 脂肪 {Math.round(totals.fat_g)}/{Math.round(target.fat_g)}g
            </Muted>
            <Muted>{target.basis?.explain ?? ""}</Muted>
            <Text style={styles.mealsTitle}>已记录</Text>
            {nutrition?.meals.length ? (
              nutrition.meals.map((m) => (
                <Text key={m.id} style={styles.mealLine}>
                  {MEAL_LABELS[m.meal_type] ?? m.meal_type} · {m.title} · {Math.round(m.kcal)} 千卡{m.source === "photo" ? " · 拍照" : ""}
                </Text>
              ))
            ) : (
              <Muted>今天还没有记录。</Muted>
            )}
          </>
        ) : (
          <Muted>{error ?? "先去身体档案完成授权与身高体重，才会生成营养目标。"}</Muted>
        )}
      </Card>

      <Card>
        <Title>记录一餐</Title>
        <View style={{ flexDirection: "row", flexWrap: "wrap", marginBottom: spacing.sm }}>
          {(Object.keys(MEAL_LABELS) as Array<keyof typeof MEAL_LABELS>).map((k) => (
            <Pill key={k} text={MEAL_LABELS[k]} active={mealType === k} onPress={() => setMealType(k)} tone="nutrition" />
          ))}
        </View>

        <Btn text={photo ? "重新拍餐食照片" : "拍餐食照片"} tone="nutrition" onPress={takePhoto} />
        {photo ? <Muted>照片：{photo}</Muted> : null}
        <Btn
          text={recognizing ? "正在识别…" : "用 AI 识别这张照片"}
          tone="ghost"
          loading={recognizing}
          onPress={recognize}
        />
        <Muted>{caps?.ai_food_vision.note ?? "正在读取服务端能力状态…"}</Muted>

        <Field label="筛选食物" value={filter} onChangeText={setFilter} placeholder="输入食物名，如 鸡胸" />
        <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: spacing.sm }}>
          <View style={{ flexDirection: "row" }}>
            {shown.slice(0, 24).map((f) => (
              <Pill key={f.slug} text={f.name} active={picks.some((p) => p.slug === f.slug)} onPress={() => addPick(f)} tone="nutrition" />
            ))}
          </View>
        </ScrollView>

        {picks.map((p) => (
          <View key={p.slug} style={styles.pickRow}>
            <Text style={styles.pickName}>{p.name}</Text>
            <Field label="份量（克）" value={p.grams} onChangeText={(v) => updateGrams(p.slug, v)} keyboardType="decimal-pad" />
          </View>
        ))}

        <Btn text="估算这一餐" loading={busy && !manualOpen} onPress={runEstimate} />
        {estimate ? (
          <Text style={styles.estimate}>
            这一餐约 {Math.round(estimate.kcal)} 千卡 · 蛋白 {Math.round(estimate.protein_g)}g · 碳水{" "}
            {Math.round(estimate.carbs_g)}g · 脂肪 {Math.round(estimate.fat_g)}g
          </Text>
        ) : null}
        <Btn text="保存这一餐" tone="nutrition" loading={busy && !manualOpen} onPress={saveMeal} />

        {message ? <Text style={styles.message}>{message}</Text> : null}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </Card>

      <Card>
        <Title>吃起来不方便估算？手动记</Title>
        <Muted>外卖或餐厅的菜，直接按包装或店家标注的热量填写。</Muted>
        <Btn text={manualOpen ? "收起手动记录" : "展开手动记录"} tone="ghost" onPress={() => setManualOpen(!manualOpen)} />
        {manualOpen ? (
          <>
            <Field label="这一餐是什么" value={manualTitle} onChangeText={setManualTitle} placeholder="牛肉面 + 卤蛋" />
            <Field label="热量（千卡）" value={manualKcal} onChangeText={setManualKcal} keyboardType="decimal-pad" placeholder="650" />
            <Field label="蛋白质（克，可留空）" value={manualProtein} onChangeText={setManualProtein} keyboardType="decimal-pad" placeholder="30" />
            <Btn text="保存手动记录" tone="nutrition" loading={busy && manualOpen} onPress={saveManual} />
          </>
        ) : null}
      </Card>

      <Card>
        <Title>说明</Title>
        <Text style={ui.muted}>
          营养数值由内置食物库按你的份量折算，属于估算，包装食品以外包装标注为准。
          {"\n"}AI 识别只在你按下识别按钮时调用服务端配置的视觉模型，返回的是候选食物，份量必须由你确认后才记账；
          服务端没有配置模型时会直接提示不可用，不会把"手动挑选食物"写成"AI 识别"。
        </Text>
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  numbers: { flexDirection: "row", marginVertical: spacing.sm },
  numBox: { flex: 1, backgroundColor: colors.cardSoft, borderRadius: radius.sm, padding: spacing.sm, marginRight: 8 },
  numBig: { color: colors.nutrition, fontSize: 20, fontWeight: "800" },
  numLabel: { color: colors.muted, fontSize: 11, marginTop: 2 },
  mealsTitle: { color: colors.text, fontSize: 14, fontWeight: "700", marginTop: spacing.sm },
  mealLine: { color: colors.text, fontSize: 13, lineHeight: 21 },
  pickRow: { flexDirection: "row", alignItems: "flex-end" },
  pickName: { color: colors.text, fontSize: 14, flex: 1, paddingBottom: 12 },
  estimate: { color: colors.nutrition, fontSize: 14, lineHeight: 21, marginTop: spacing.sm },
  message: { color: colors.nutrition, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
  error: { color: colors.danger, fontSize: 13, marginTop: spacing.sm, lineHeight: 19 },
});
