import { SseDecoder, parseFrame, splitFrames } from "../src/api/sse";
import type { ChatEvent } from "../src/api/sse";

describe("SSE 分帧与解析（原生端流式对话的基础）", () => {
  test("splitFrames 保留半帧", () => {
    const [frames, rest] = splitFrames('data: {"type":"delta","text":"你"}\n\ndata: {"type":"del');
    expect(frames).toHaveLength(1);
    expect(rest.startsWith("data: ")).toBe(true);
  });

  test("parseFrame 解析 delta", () => {
    const evt = parseFrame('data: {"type":"delta","text":"你好"}');
    expect(evt).toEqual({ type: "delta", text: "你好" });
  });

  test("坏 JSON 不抛错，标记 unknown", () => {
    const evt = parseFrame("data: {not json");
    expect(evt?.type).toBe("unknown");
  });

  test("非 data 帧返回 null", () => {
    expect(parseFrame(": heartbeat")).toBeNull();
  });

  test("跨 chunk 的事件不会丢，也不会重复", () => {
    const seen: ChatEvent[] = [];
    const decoder = new SseDecoder();
    decoder.push('data: {"type":"delta","text":"前半', (e) => seen.push(e));
    decoder.push('"}\n\ndata: {"type":"delta","text":"后半"}\n\n', (e) => seen.push(e));
    decoder.flush((e) => seen.push(e));
    expect(seen).toHaveLength(2);
    expect(seen.map((e) => (e.type === "delta" ? e.text : ""))).toEqual(["前半", "后半"]);
  });

  test("evidence / truth 事件字段完整传给界面", () => {
    const seen: ChatEvent[] = [];
    const decoder = new SseDecoder();
    decoder.push(
      'data: {"type":"evidence","status":"ok","elapsed_ms":12,"error_kind":null,"degraded":false,' +
        '"note":"","injected":true,"items":[{"marker":"E1","title":"预算.txt","filename":"预算.txt",' +
        '"chunk_idx":0,"publisher":null,"source_status_label":"你上传的文件，未登记来源","stale":false,' +
        '"score":0.9,"quote":"预算 1200 元"}]}\n\n' +
        'data: {"type":"truth","verdict":"ok","verdict_label":"有逐字一致的证据引用","message_id":7,' +
        '"claims":[{"text":"预算 1200 元","claim_type":"literal_match","evidence_markers":["E1"],' +
        '"verifier_status":"ok","verifier_note":null}]}\n\n',
      (e) => seen.push(e),
    );
    expect(seen).toHaveLength(2);
    const evidence = seen[0];
    expect(evidence.type).toBe("evidence");
    if (evidence.type === "evidence") {
      expect(evidence.items[0].marker).toBe("E1");
      expect(evidence.items[0].source_status_label).toContain("未登记来源");
    }
    const truth = seen[1];
    expect(truth.type).toBe("truth");
    if (truth.type === "truth") {
      expect(truth.verdict).toBe("ok");
      expect(truth.claims[0].evidence_markers).toEqual(["E1"]);
      expect(truth.message_id).toBe(7);
    }
  });

  test("结束后残留帧被 flush 掉", () => {
    const seen: ChatEvent[] = [];
    const decoder = new SseDecoder();
    decoder.push('data: {"type":"done","message_id":3,"truth_verdict":"ok"}', (e) => seen.push(e));
    expect(seen).toHaveLength(0);
    decoder.flush((e) => seen.push(e));
    expect(seen).toHaveLength(1);
    expect(seen[0].type).toBe("done");
  });
});
