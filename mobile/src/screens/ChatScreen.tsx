import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import * as DocumentPicker from "expo-document-picker";

import { api, ApiError } from "../api/client";
import type {
  Conversation,
  ConversationTruthItem,
  EvidenceEvent,
  Message,
  TruthEvent,
} from "../api/types";
import { theme, verdictColor } from "../theme";
import { accountTitle, guestHint } from "../auth/policy";
import type { User } from "../api/types";

type Props = {
  onLogout: () => void;
  user?: User | null;
  /** 访客点"绑定邮箱"时切到绑定流程 */
  onBindAccount?: () => void;
  /** 旧设备给新设备授权 */
  onApproveDevice?: () => void;
};

export function ChatScreen({ onLogout, user, onBindAccount, onApproveDevice }: Props) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentId, setCurrentId] = useState<number | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [truth, setTruth] = useState<Record<number, ConversationTruthItem>>({});
  const [streamText, setStreamText] = useState<string | null>(null);
  const [liveEvidence, setLiveEvidence] = useState<EvidenceEvent | null>(null);
  const [liveTruth, setLiveTruth] = useState<TruthEvent | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(false);
  const abortRef = useRef<((reason?: string) => void) | null>(null);
  const listRef = useRef<FlatList<Message>>(null);

  const loadConversations = useCallback(async () => {
    try {
      setConversations(await api.conversations());
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onLogout();
      else setError(err instanceof Error ? err.message : "加载会话失败");
    }
  }, [onLogout]);

  const loadTruth = useCallback(async (conversationId: number) => {
    try {
      const data = await api.conversationTruth(conversationId);
      const next: Record<number, ConversationTruthItem> = {};
      for (const item of data.items) next[item.message_id] = item;
      setTruth(next);
    } catch {
      // 真实性摘要属于增强信息：拿不到不阻塞聊天
    }
  }, []);

  const openConversation = useCallback(
    async (id: number) => {
      setCurrentId(id);
      setLoading(true);
      setError(null);
      setNotice(null);
      setLiveEvidence(null);
      setLiveTruth(null);
      try {
        const detail = await api.conversation(id);
        setMessages(detail.messages);
        void loadTruth(id);
      } catch (err) {
        setError(err instanceof Error ? err.message : "打开对话失败");
        setMessages([]);
      } finally {
        setLoading(false);
      }
    },
    [loadTruth],
  );

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  async function startNew() {
    try {
      const conv = await api.createConversation();
      setConversations((prev) => [conv, ...prev]);
      setCurrentId(conv.id);
      setMessages([]);
      setNotice(null);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建对话失败");
    }
  }

  async function send() {
    const value = prompt.trim();
    if (!value || sending) return;
    setSending(true);
    setError(null);
    setNotice(null);
    setStreamText("");
    setLiveEvidence(null);
    setLiveTruth(null);
    let id = currentId;
    try {
      if (id === null) {
        const conv = await api.createConversation();
        setConversations((prev) => [conv, ...prev]);
        id = conv.id;
        setCurrentId(conv.id);
        setMessages([]);
      }
      setPrompt("");
      setMessages((prev) => [
        ...prev,
        {
          id: -Date.now(),
          conversation_id: id as number,
          role: "user",
          content: value,
          model_slug: null,
          created_at: new Date().toISOString(),
        },
      ]);

      // 没有任何 Key 时后端会 409：如实只存云端，不伪造回复
      const catalog = await api.models();
      if (catalog.configured_count === 0) {
        const out = await api.sendOffline(id, value);
        setMessages((prev) => [...prev, out.message]);
        setNotice(out.notice);
        setStreamText(null);
        await loadConversations();
        return;
      }

      let acc = "";
      const controller = new AbortController();
      abortRef.current = (reason?: string) => controller.abort(reason);
      await api.streamChat(
        id,
        value,
        null,
        (event) => {
          switch (event.type) {
            case "delta":
              acc += event.text;
              setStreamText(acc);
              break;
            case "evidence":
              setLiveEvidence(event);
              break;
            case "truth":
              setLiveTruth(event);
              break;
            case "meta":
              setNotice(
                `模型 ${event.label}${
                  event.retrieval_status === "ok" ? " · 已注入证据" : ` · 检索 ${event.retrieval_status}`
                }${event.notice ? " · " + event.notice : ""}`,
              );
              break;
            case "warning":
              setNotice(event.message);
              break;
            case "error":
              setError(event.message);
              break;
            default:
              break;
          }
        },
        { signal: controller.signal },
      );
      setStreamText(null);
      abortRef.current = null;
      await openConversation(id);
      await loadConversations();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setNotice(err.message);
        setStreamText(null);
      } else if (err instanceof Error && err.name === "AbortError") {
        setNotice("已停止生成，已生成的内容已保存在云端。");
        setStreamText(null);
        if (id !== null) await openConversation(id);
      } else {
        setError(err instanceof Error ? err.message : "发送失败");
        setStreamText(null);
      }
    } finally {
      setSending(false);
    }
  }

  async function pickFile() {
    try {
      const picked = await DocumentPicker.getDocumentAsync({ copyToCacheDirectory: true });
      if (picked.canceled || !picked.assets?.length) return;
      const asset = picked.assets[0];
      setNotice("正在上传文件…");
      const file = await api.uploadKnowledge({
        uri: asset.uri,
        name: asset.name,
        mimeType: asset.mimeType || "application/octet-stream",
      });
      setNotice(`已上传《${file.filename}》，切片 ${file.chunk_count} 段，可在下一条消息里被检索引用。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    }
  }

  function renderMessage({ item }: { item: Message }) {
    const meta = truth[item.id];
    return (
      <View style={[styles.bubble, item.role === "user" ? styles.bubbleUser : styles.bubbleAi]}>
        <Text style={styles.role}>{item.role === "user" ? "你" : "盐AI"}</Text>
        <Text style={styles.content}>{item.content}</Text>
        {item.role === "assistant" && meta && (
          <View style={styles.truthRow}>
            <Text style={[styles.verdict, { borderColor: verdictColor(meta.truth_verdict) }]}>
              {meta.verdict_label}
            </Text>
            {meta.evidence.map((ev) => (
              <Text key={ev.marker} style={styles.cite}>
                [{ev.marker}] {ev.title}
              </Text>
            ))}
          </View>
        )}
        {item.model_slug && <Text style={styles.modelTag}>{item.model_slug}</Text>}
      </View>
    );
  }

  if (currentId === null) {
    return (
      <View style={styles.root}>
        <View style={styles.header}>
          <Text style={styles.title}>对话</Text>
          <Pressable onPress={onLogout}>
            <Text style={styles.link}>退出</Text>
          </Pressable>
        </View>
        <View style={styles.accountBar}>
          <Text style={styles.accountLabel}>{accountTitle(user ?? null)}</Text>
          {onApproveDevice && (
            <Pressable onPress={onApproveDevice}>
              <Text style={styles.link}>授权新设备</Text>
            </Pressable>
          )}
          {guestHint(user ?? null) && onBindAccount && (
            <Pressable onPress={onBindAccount}>
              <Text style={styles.link}>绑定邮箱同步</Text>
            </Pressable>
          )}
        </View>
        {error && <Text style={styles.error}>{error}</Text>}
        <FlatList
          data={conversations}
          keyExtractor={(c) => String(c.id)}
          renderItem={({ item }) => (
            <Pressable style={styles.convRow} onPress={() => void openConversation(item.id)}>
              <Text style={styles.convTitle}>{item.title || "未命名对话"}</Text>
              <Text style={styles.convTime}>{new Date(item.updated_at).toLocaleString()}</Text>
            </Pressable>
          )}
          ListEmptyComponent={<Text style={styles.empty}>还没有对话，点右下角新建。</Text>}
          contentContainerStyle={{ paddingBottom: 90 }}
        />
        <Pressable style={styles.fab} onPress={startNew}>
          <Text style={styles.fabText}>新建对话</Text>
        </Pressable>
      </View>
    );
  }

  return (
    <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={styles.root}>
      <View style={styles.header}>
        <Pressable
          onPress={() => {
            abortRef.current?.("leave");
            setCurrentId(null);
            setMessages([]);
            setStreamText(null);
            setLiveEvidence(null);
            setLiveTruth(null);
            void loadConversations();
          }}
        >
          <Text style={styles.link}>返回</Text>
        </Pressable>
        <Text style={styles.title}>聊天</Text>
        <Pressable onPress={pickFile}>
          <Text style={styles.link}>上传文件</Text>
        </Pressable>
      </View>

      {loading ? (
        <View style={styles.center}>
          <ActivityIndicator color={theme.accent} />
        </View>
      ) : (
        <FlatList
          ref={listRef}
          data={messages}
          keyExtractor={(m) => String(m.id)}
          renderItem={renderMessage}
          contentContainerStyle={{ padding: 12, paddingBottom: 24 }}
          onContentSizeChange={() => listRef.current?.scrollToEnd({ animated: true })}
        />
      )}

      {liveEvidence && (
        <ScrollView horizontal style={styles.evidenceStrip} contentContainerStyle={{ paddingHorizontal: 12, gap: 8 }}>
          <Text style={styles.evidenceStatus}>
            {liveEvidence.status === "ok"
              ? `本次引用 ${liveEvidence.items.length} 条证据`
              : liveEvidence.note || "本次回答没有证据依据"}
          </Text>
          {liveEvidence.items.map((ev) => (
            <Text key={ev.marker} style={styles.cite} numberOfLines={1}>
              [{ev.marker}] {ev.title}
            </Text>
          ))}
        </ScrollView>
      )}

      {streamText !== null && (
        <ScrollView style={styles.streamBox} contentContainerStyle={{ padding: 12 }}>
          <Text style={styles.streamText}>{streamText || "正在生成…"}</Text>
          {liveTruth && (
            <Text style={[styles.verdict, { borderColor: verdictColor(liveTruth.verdict) }]}>
              {liveTruth.verdict_label} · 逐句核验 {liveTruth.claims.length} 句
            </Text>
          )}
        </ScrollView>
      )}

      {notice && <Text style={styles.notice}>{notice}</Text>}
      {error && <Text style={styles.error}>{error}</Text>}

      <View style={styles.composer}>
        <TextInput
          style={styles.input}
          value={prompt}
          onChangeText={setPrompt}
          placeholder="向盐AI提问…"
          placeholderTextColor={theme.textDim}
          multiline
        />
        {sending ? (
          <Pressable
            style={[styles.sendBtn, { backgroundColor: theme.bad }]}
            onPress={() => abortRef.current?.("stop")}
          >
            <Text style={styles.sendText}>停止</Text>
          </Pressable>
        ) : (
          <Pressable style={styles.sendBtn} onPress={send} disabled={sending}>
            <Text style={styles.sendText}>发送</Text>
          </Pressable>
        )}
      </View>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  accountBar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingBottom: 10,
  },
  accountLabel: { color: theme.textDim, fontSize: 12 },
  root: { flex: 1, backgroundColor: theme.bg },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: theme.border,
  },
  title: { color: theme.text, fontSize: 16, fontWeight: "600" },
  link: { color: theme.accent, fontSize: 14 },
  convRow: { paddingHorizontal: 16, paddingVertical: 14, borderBottomWidth: 1, borderBottomColor: theme.border },
  convTitle: { color: theme.text, fontSize: 15 },
  convTime: { color: theme.textDim, fontSize: 11, marginTop: 4 },
  empty: { color: theme.textDim, textAlign: "center", marginTop: 40 },
  fab: {
    position: "absolute",
    right: 18,
    bottom: 28,
    backgroundColor: theme.accent,
    borderRadius: 999,
    paddingHorizontal: 18,
    paddingVertical: 12,
  },
  fabText: { color: "#fff", fontWeight: "600" },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  bubble: { borderRadius: 14, padding: 12, marginBottom: 10, borderWidth: 1 },
  bubbleUser: { backgroundColor: theme.panelSoft, borderColor: theme.border, alignSelf: "flex-end", maxWidth: "88%" },
  bubbleAi: { backgroundColor: theme.panel, borderColor: theme.border, alignSelf: "flex-start", maxWidth: "94%" },
  role: { color: theme.textDim, fontSize: 11, marginBottom: 6 },
  content: { color: theme.text, fontSize: 15, lineHeight: 22 },
  modelTag: { color: theme.textDim, fontSize: 10, marginTop: 8 },
  truthRow: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 8 },
  verdict: {
    color: theme.textDim,
    fontSize: 10,
    borderWidth: 1,
    borderRadius: 999,
    paddingHorizontal: 8,
    paddingVertical: 3,
    overflow: "hidden",
  },
  cite: {
    color: theme.textDim,
    fontSize: 10,
    borderWidth: 1,
    borderColor: theme.border,
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 3,
    maxWidth: 220,
  },
  evidenceStrip: { maxHeight: 44, borderTopWidth: 1, borderTopColor: theme.border },
  evidenceStatus: { color: theme.textDim, fontSize: 11, alignSelf: "center" },
  streamBox: { maxHeight: 160, backgroundColor: theme.panel, marginHorizontal: 12, borderRadius: 12 },
  streamText: { color: theme.text, fontSize: 14, lineHeight: 21 },
  notice: { color: theme.warn, fontSize: 11, paddingHorizontal: 16, paddingVertical: 6 },
  error: { color: theme.bad, fontSize: 12, paddingHorizontal: 16, paddingVertical: 6 },
  composer: {
    flexDirection: "row",
    alignItems: "flex-end",
    gap: 8,
    padding: 12,
    borderTopWidth: 1,
    borderTopColor: theme.border,
  },
  input: {
    flex: 1,
    maxHeight: 120,
    backgroundColor: theme.panelSoft,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: theme.text,
    borderWidth: 1,
    borderColor: theme.border,
  },
  sendBtn: { backgroundColor: theme.accent, borderRadius: 12, paddingHorizontal: 16, paddingVertical: 12 },
  sendText: { color: "#fff", fontWeight: "600" },
});
