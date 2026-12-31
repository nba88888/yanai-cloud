import React, { useEffect, useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from "react-native";
import { StatusBar } from "expo-status-bar";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import { auth, loadServerBase, restoreSession } from "./src/api/client";
import type { Athlete } from "./src/api/types";
import DietScreen from "./src/screens/DietScreen";
import LoginScreen from "./src/screens/LoginScreen";
import ProfileScreen from "./src/screens/ProfileScreen";
import ProgressScreen from "./src/screens/ProgressScreen";
import TodayScreen from "./src/screens/TodayScreen";
import TrainScreen from "./src/screens/TrainScreen";
import { colors, spacing } from "./src/theme";

type Tab = "today" | "train" | "diet" | "progress" | "me";

const TABS: Array<{ key: Tab; label: string }> = [
  { key: "today", label: "今天" },
  { key: "train", label: "训练" },
  { key: "diet", label: "饮食" },
  { key: "progress", label: "进度" },
  { key: "me", label: "我的" },
];

export default function App() {
  const [booting, setBooting] = useState(true);
  const [athlete, setAthlete] = useState<Athlete | null>(null);
  const [tab, setTab] = useState<Tab>("today");
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    (async () => {
      await loadServerBase();
      const has = await restoreSession();
      if (has) {
        try {
          setAthlete(await auth.me());
        } catch {
          setAthlete(null);
        }
      }
      setBooting(false);
    })();
  }, []);

  const bump = () => setRefreshKey((k) => k + 1);

  if (booting) {
    return (
      <View style={{ flex: 1, backgroundColor: colors.bg, alignItems: "center", justifyContent: "center" }}>
        <ActivityIndicator color={colors.strength} />
        <Text style={{ color: colors.muted, marginTop: spacing.sm }}>正在打开 YAN FITNESS…</Text>
      </View>
    );
  }

  if (!athlete) {
    return (
      <SafeAreaProvider>
        <StatusBar style="light" />
        <SafeAreaView style={{ flex: 1, backgroundColor: colors.bg }} edges={["top", "bottom"]}>
          <LoginScreen onLoggedIn={(a) => { setAthlete(a); bump(); }} />
        </SafeAreaView>
      </SafeAreaProvider>
    );
  }

  return (
    <SafeAreaProvider>
      <StatusBar style="light" />
      <SafeAreaView style={{ flex: 1, backgroundColor: colors.bg }} edges={["top", "bottom"]}>
        <View style={{ flex: 1 }}>
          {tab === "today" ? (
            <TodayScreen refreshKey={refreshKey} onGoTrain={() => setTab("train")} onGoDiet={() => setTab("diet")} onGoProfile={() => setTab("me")} />
          ) : null}
          {tab === "train" ? <TrainScreen refreshKey={refreshKey} /> : null}
          {tab === "diet" ? <DietScreen refreshKey={refreshKey} onSaved={bump} /> : null}
          {tab === "progress" ? <ProgressScreen refreshKey={refreshKey} onSaved={bump} /> : null}
          {tab === "me" ? <ProfileScreen athlete={athlete} onLogout={() => { setAthlete(null); setTab("today"); }} /> : null}
        </View>
        <View style={styles.tabBar}>
          {TABS.map((t) => (
            <Pressable key={t.key} onPress={() => setTab(t.key)} style={styles.tab}>
              <Text style={[styles.tabText, tab === t.key && styles.tabActive]}>{t.label}</Text>
            </Pressable>
          ))}
        </View>
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  tabBar: {
    flexDirection: "row",
    borderTopWidth: 1,
    borderTopColor: colors.border,
    backgroundColor: colors.card,
    paddingVertical: 10,
  },
  tab: { flex: 1, alignItems: "center" },
  tabText: { color: colors.muted, fontSize: 13 },
  tabActive: { color: colors.strength, fontWeight: "700" },
});
