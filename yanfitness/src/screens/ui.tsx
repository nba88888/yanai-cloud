import React from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View, type TextInputProps } from "react-native";

import { colors, radius, spacing } from "../theme";

export function Card({ children, style }: { children: React.ReactNode; style?: object }) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function Title({ children }: { children: React.ReactNode }) {
  return <Text style={styles.title}>{children}</Text>;
}

export function Label({ children }: { children: React.ReactNode }) {
  return <Text style={styles.label}>{children}</Text>;
}

export function Muted({ children }: { children: React.ReactNode }) {
  return <Text style={styles.muted}>{children}</Text>;
}

export function Btn({
  text,
  onPress,
  tone = "strength",
  disabled,
  loading,
}: {
  text: string;
  onPress: () => void;
  tone?: "strength" | "nutrition" | "ghost" | "danger";
  disabled?: boolean;
  loading?: boolean;
}) {
  const bg =
    tone === "nutrition" ? colors.nutrition : tone === "danger" ? colors.danger : tone === "ghost" ? colors.cardSoft : colors.strength;
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled || loading}
      style={({ pressed }) => [
        styles.btn,
        { backgroundColor: bg, opacity: disabled ? 0.45 : pressed ? 0.82 : 1 },
      ]}
    >
      {loading ? <ActivityIndicator color={colors.bg} /> : <Text style={[styles.btnText, tone === "ghost" && { color: colors.text }]}>{text}</Text>}
    </Pressable>
  );
}

export function Field(props: TextInputProps & { label: string }) {
  const { label, ...rest } = props;
  return (
    <View style={{ marginBottom: spacing.sm }}>
      <Text style={styles.label}>{label}</Text>
      <TextInput
        {...rest}
        placeholderTextColor={colors.muted}
        style={[styles.input, rest.style]}
        keyboardType={rest.keyboardType ?? "default"}
      />
    </View>
  );
}

export function Pill({ text, active, onPress, tone = "strength" }: { text: string; active: boolean; onPress: () => void; tone?: "strength" | "nutrition" }) {
  const activeBg = tone === "nutrition" ? colors.nutritionSoft : colors.strengthSoft;
  const activeBorder = tone === "nutrition" ? colors.nutrition : colors.strength;
  return (
    <Pressable
      onPress={onPress}
      style={[styles.pill, { backgroundColor: active ? activeBg : colors.cardSoft, borderColor: active ? activeBorder : colors.border }]}
    >
      <Text style={{ color: active ? colors.text : colors.muted, fontSize: 13 }}>{text}</Text>
    </Pressable>
  );
}

export const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.card,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.md,
    marginBottom: spacing.md,
  },
  title: { color: colors.text, fontSize: 17, fontWeight: "700", marginBottom: spacing.sm },
  label: { color: colors.muted, fontSize: 12, marginBottom: 6 },
  muted: { color: colors.muted, fontSize: 13, lineHeight: 20 },
  btn: { borderRadius: radius.sm, paddingVertical: 13, alignItems: "center", marginTop: spacing.sm },
  btnText: { color: colors.bg, fontWeight: "700", fontSize: 15 },
  input: {
    backgroundColor: colors.cardSoft,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.border,
    color: colors.text,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  pill: { borderRadius: 999, borderWidth: 1, paddingHorizontal: 12, paddingVertical: 6, marginRight: 8, marginBottom: 8 },
});
