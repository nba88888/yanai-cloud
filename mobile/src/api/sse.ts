/**
 * SSE 解析（纯函数，可单测）：把服务端 `data: {...}\n\n` 帧流拆成事件。
 * 原生端用 expo/fetch 拿 ReadableStream；这里只处理分帧与 JSON，不关心网络。
 */
import type {
  EvidenceEvent,
  StreamMeta,
  StreamUsage,
  TruthEvent,
} from "./types";

export type ChatEvent =
  | StreamMeta
  | EvidenceEvent
  | TruthEvent
  | StreamUsage
  | { type: "delta"; text: string }
  | { type: "warning"; message: string }
  | { type: "error"; message: string }
  | { type: "done"; message_id?: number | null; truth_verdict?: string | null }
  | { type: "unknown"; raw: string };

/** 从缓冲区里切出完整帧，返回 [事件列表, 剩余缓冲]。 */
export function splitFrames(buffer: string): [string[], string] {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  return [parts, rest];
}

/** 一帧 SSE 文本 → 事件对象；解析失败返回 unknown，不抛错（流不能因为一帧坏掉就中断）。 */
export function parseFrame(frame: string): ChatEvent | null {
  const line = frame.split("\n").find((l) => l.startsWith("data: "));
  if (!line) return null;
  const raw = line.slice(6);
  try {
    const evt = JSON.parse(raw) as { type?: string };
    if (!evt || typeof evt.type !== "string") return { type: "unknown", raw };
    return evt as ChatEvent;
  } catch {
    return { type: "unknown", raw };
  }
}

/** 流式增量器：喂 chunk，回调事件；保证跨 chunk 的半帧不会丢。 */
export class SseDecoder {
  private buffer = "";

  push(chunk: string, onEvent: (event: ChatEvent) => void): void {
    this.buffer += chunk;
    const [frames, rest] = splitFrames(this.buffer);
    this.buffer = rest;
    for (const frame of frames) {
      const evt = parseFrame(frame);
      if (evt) onEvent(evt);
    }
  }

  /** 流结束时把残留的最后一帧也吃掉（服务端可能没补空行）。 */
  flush(onEvent: (event: ChatEvent) => void): void {
    if (!this.buffer.trim()) return;
    const evt = parseFrame(this.buffer);
    if (evt) onEvent(evt);
    this.buffer = "";
  }
}
