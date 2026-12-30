"""从对话中识别值得长期记住的信息。

当前是**规则抽取**（不依赖模型 Key，也不需要付费调用）：
- 按句式线索分类，命中即产出候选；
- 敏感信息（手机号、身份证、银行卡、密码、Key、详细住址）单独标记，默认只进"待授权"；
- 是否入库、是否自动保存由 memory_service 结合用户开关决定。
随机文本不会被收录，宁可少记也不乱记。
"""

import re
from dataclasses import dataclass

CATEGORY_CUES: dict[str, tuple[str, ...]] = {
    "core": ("我叫", "我是", "我的名字", "我住在", "我今年", "我的职业", "我在", "岁"),
    "preference": ("我喜欢", "我讨厌", "我偏好", "我更愿意", "我不喜欢", "习惯", "以后都", "请用", "别用"),
    "project": ("我的项目", "我在做", "我在开发", "正在开发", "正在做", "我在建", "项目叫", "我们的产品"),
    "experience": ("我经历", "上次", "之前我", "以前我", "那一次", "我记得"),
    "knowledge": ("结论是", "我查到", "事实是", "原理是", "定义是", "经验是"),
    "task": ("待办", "提醒我", "明天要", "下周要", "需要完成", "计划是", "我要做"),
}

CATEGORY_LABEL = {
    "core": "核心记忆",
    "preference": "用户偏好",
    "project": "项目记忆",
    "experience": "经历记忆",
    "knowledge": "知识记忆",
    "task": "任务记忆",
}

SENSITIVE_PATTERNS: list[tuple[str, str]] = [
    ("phone", r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    ("id_card", r"(?<!\d)\d{17}[\dXx](?!\d)"),
    ("bank_card", r"(?<!\d)\d{16,19}(?!\d)"),
    ("password", r"(密码|口令|passwd|password)\s*[:：=]?\s*\S{4,}"),
    ("api_key", r"(?<![A-Za-z0-9_\-])(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,})(?![A-Za-z0-9_\-])"),
    ("address", r"([\u4e00-\u9fa5]{2,}(路|街|小区|巷|号楼|单元)\s*\d*号?)"),
    ("email", r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"),
]

_SPLIT = re.compile(r"[。！？!?；;\n]+")


@dataclass
class Candidate:
    category: str
    title: str
    content: str
    confidence: float
    sensitive: bool = False
    sensitive_kind: str | None = None


def detect_sensitive(text: str) -> tuple[bool, str | None]:
    for kind, pattern in SENSITIVE_PATTERNS:
        if re.search(pattern, text):
            return True, kind
    return False, None


def _title_of(sentence: str) -> str:
    clean = sentence.strip(" ，,、:：")
    return (clean[:40] + "…") if len(clean) > 40 else clean


def extract_candidates(text: str) -> list[Candidate]:
    """返回按句式线索命中的候选记忆；一条输入最多 5 条，避免刷屏。"""
    out: list[Candidate] = []
    for raw in _SPLIT.split(text):
        sentence = raw.strip()
        if len(sentence) < 6 or len(sentence) > 180:
            continue
        matched = False
        # 选“最具体的线索”：命中的线索越长，说明句式越明确。
        # 例如“我在做盐AI这个项目”同时命中 core 的“我在”和 project 的“我在做”，
        # 应当按更长的“我在做”归到项目记忆，而不是被 core 抢走。
        best: tuple[int, str] | None = None
        for category, cues in CATEGORY_CUES.items():
            hit_cue = max((cue for cue in cues if cue in sentence), key=len, default=None)
            if hit_cue is None:
                continue
            if best is None or len(hit_cue) > best[0]:
                best = (len(hit_cue), category)
        if best is not None:
            category = best[1]
            cues = CATEGORY_CUES[category]
            sensitive, kind = detect_sensitive(sentence)
            # 线索越具体，置信度越高
            hits = sum(1 for cue in cues if cue in sentence)
            confidence = min(0.55 + 0.12 * hits + (0.1 if category in ("core", "preference") else 0), 0.92)
            matched = True
            out.append(
                Candidate(
                    category=category,
                    title=_title_of(sentence),
                    content=sentence,
                    confidence=round(confidence, 2),
                    sensitive=sensitive,
                    sensitive_kind=kind,
                )
            )
            break
        if not matched:
            # 没有句式线索但含敏感信息：只作为"待授权"候选，绝不自动入库
            sensitive, kind = detect_sensitive(sentence)
            if sensitive and 8 <= len(sentence) <= 180:
                out.append(Candidate("core", _title_of(sentence), sentence, 0.5, True, kind))
        if len(out) >= 5:
            break
    return out


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text).strip("，。！？；,.;!")
