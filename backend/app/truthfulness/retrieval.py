"""检索结果的纯数据包装（T1 只做形状与裁剪；接入聊天链路在 T2）。

约束（§13.1 T-UNIT-RET）：
    - 只用 dataclass，返回里不含任何 ORM 实例（避免跨线程使用 Session）；
    - 四种 status：ok / empty / error / timeout（外加 no_channel，见 §1.2）；
    - 预算裁剪后必须重新编号，保证 marker 与 evidence 一一对应；
    - 异常一律转成 status=error，不向上抛。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

RETRIEVAL_STATUSES: tuple[str, ...] = ("ok", "empty", "error", "timeout", "no_channel")


@dataclass(frozen=True)
class RetrievalHit:
    file_id: int | None
    filename: str
    chunk_idx: int
    text: str
    score: float
    source_id: int | None = None


@dataclass(frozen=True)
class RetrievalResult:
    status: str
    hits: tuple[RetrievalHit, ...] = field(default_factory=tuple)
    error_kind: str | None = None
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if self.status not in RETRIEVAL_STATUSES:
            raise ValueError(f"非法检索状态：{self.status}")

    @classmethod
    def ok(cls, hits: list[RetrievalHit], *, elapsed_ms: int = 0) -> "RetrievalResult":
        return cls("ok" if hits else "empty", tuple(hits), None, elapsed_ms)

    @classmethod
    def error(cls, error_kind: str, *, elapsed_ms: int = 0) -> "RetrievalResult":
        """任何检索异常/池超时/熔断都在这里收敛，不抛给调用方。"""
        return cls("error", (), error_kind, elapsed_ms)


def dedupe_hits(hits: list[RetrievalHit]) -> list[RetrievalHit]:
    """同一文件同一片只保留最高分的一条（保持首次出现顺序）。"""
    best: dict[tuple[int | None, int], RetrievalHit] = {}
    order: list[tuple[int | None, int]] = []
    for hit in hits:
        key = (hit.file_id, hit.chunk_idx)
        current = best.get(key)
        if current is None:
            best[key] = hit
            order.append(key)
        elif hit.score > current.score:
            best[key] = hit
    return [best[key] for key in order]


def apply_budget(hits: list[RetrievalHit], *, budget_chars: int, limit: int = 8) -> list[RetrievalHit]:
    """按字数预算裁剪；返回新列表（marker 由调用方按返回顺序重新编号 E1..En）。"""
    selected: list[RetrievalHit] = []
    used = 0
    for hit in dedupe_hits(hits)[:limit]:
        cost = len(hit.text)
        if selected and used + cost > budget_chars:
            break
        selected.append(hit)
        used += cost
    return selected


def renumber(hits: list[RetrievalHit]) -> list[tuple[str, RetrievalHit]]:
    """裁剪后重新编号，避免出现 E1、E3 这种空洞。"""
    return [(f"E{index}", hit) for index, hit in enumerate(hits, start=1)]


def trim_text(hit: RetrievalHit, max_chars: int = 400) -> RetrievalHit:
    if len(hit.text) <= max_chars:
        return hit
    return replace(hit, text=hit.text[:max_chars])
