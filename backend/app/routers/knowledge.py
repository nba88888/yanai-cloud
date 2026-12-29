"""文件知识库：安全上传、文本抽取、检索、下载、删除、AI 文档分析（流式）。"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from app.deps import CurrentUser, DbSession
from app.knowledge import storage
from app.knowledge.extract import (
    ALLOWED_EXT,
    EXT_MIME,
    MAX_FILE_BYTES,
    ExtractError,
    extract,
    sniff_ok,
)
from app.db import SessionLocal
from app.knowledge.service import (
    ANALYZE_SYSTEM,
    detect_injection,
    index_file,
    search,
    untrusted_block,
)
from app.llm.client import ModelNotConfigured, UpstreamError
from app.llm.pricing import estimate_cost
from app.llm.registry import BY_SLUG, FREE_ONLY_SLUGS, PROVIDERS
from app.llm.service import (
    CallTrace, FreeOnlyViolation, ModelCallBudgetExceeded, PartialStreamError, audit_posts,
    build_messages, failure_info, pick_model, record_usage, stream_model_controlled,
)
from app.memory.extractor import Candidate
from app.memory.service import save_candidate
from app.models import KnowledgeFile
from app.routers.models import _paid
from app.schemas import KnowledgeAnalyzeIn
from app.sessions import log_event

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])

PREVIEW_CHARS = 4000


def _out(row: KnowledgeFile, with_preview: bool = False) -> dict:
    data = {
        "id": row.id,
        "filename": row.filename,
        "ext": row.ext,
        "mime": row.mime,
        "size_bytes": row.size_bytes,
        "sha256": row.sha256,
        "status": row.status,
        "error": row.error,
        "text_chars": row.text_chars,
        "chunk_count": row.chunk_count,
        "page_count": row.page_count,
        "injection_flags": row.injection_flags,
        "injection_note": row.injection_note,
        "has_analysis": bool(row.analysis),
        "analyzed_at": row.analyzed_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    if with_preview:
        data["preview"] = (row.text_content or "")[:PREVIEW_CHARS]
        data["truncated_preview"] = len(row.text_content or "") > PREVIEW_CHARS
        data["analysis"] = row.analysis
    return data


def _own(db: DbSession, user_id: int, file_id: int) -> KnowledgeFile:
    row = db.get(KnowledgeFile, file_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文件不存在")
    return row


@router.get("/files")
def list_files(
    db: DbSession,
    user: CurrentUser,
    q: str | None = Query(default=None),
    ext: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
):
    stmt = select(KnowledgeFile).where(KnowledgeFile.user_id == user.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(KnowledgeFile.filename.ilike(like), KnowledgeFile.text_content.ilike(like)))
    if ext:
        stmt = stmt.where(KnowledgeFile.ext == ext)
    rows = list(db.scalars(stmt.order_by(KnowledgeFile.created_at.desc()).limit(limit)))
    total = db.scalar(
        select(KnowledgeFile.id).where(KnowledgeFile.user_id == user.id).with_only_columns(
            __import__("sqlalchemy").func.count()
        )
    )
    total_size = sum(r.size_bytes for r in rows)
    return {
        "files": [_out(r) for r in rows],
        "total": int(total or 0),
        "listed_size_bytes": total_size,
        "max_file_bytes": MAX_FILE_BYTES,
        "allowed_ext": sorted(ALLOWED_EXT),
    }


@router.post("/files", status_code=status.HTTP_201_CREATED)
async def upload_file(db: DbSession, user: CurrentUser, file: UploadFile = File(...)):
    raw_name = file.filename or "未命名文件"
    filename = storage.safe_filename(raw_name)
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"不支持的文件类型 {ext or '(无扩展名)'}，仅支持：PDF / Word(.docx) / Excel(.xlsx) / TXT / Markdown / CSV",
        )

    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件是空的")
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"文件超过上限（{MAX_FILE_BYTES // (1024 * 1024)}MB）")
    if not sniff_ok(ext, data[:2048]):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            "文件内容与扩展名不符（已按文件头校验），拒绝上传")

    stored, digest = await run_in_threadpool(storage.save, user.id, filename, data)

    # 同一账号重复上传同一份文件：直接返回已有记录，不重复占空间
    dup = db.execute(
        select(KnowledgeFile).where(KnowledgeFile.user_id == user.id, KnowledgeFile.sha256 == digest)
    ).scalar_one_or_none()
    if dup is not None:
        storage.remove(user.id, stored)
        return {**_out(dup), "duplicated": True, "message": "这份文件之前已经上传过，已复用原记录"}

    row = KnowledgeFile(
        user_id=user.id, filename=filename, stored_name=stored, ext=ext,
        mime=file.content_type or EXT_MIME.get(ext, "application/octet-stream"),
        size_bytes=len(data), sha256=digest, status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    path = storage.resolve(user.id, stored)
    try:
        result = await run_in_threadpool(extract, path, ext)
    except ExtractError as exc:
        row.status, row.error = "failed", str(exc)[:255]
        db.commit()
        db.refresh(row)
        return {**_out(row, with_preview=True), "duplicated": False}
    except Exception as exc:  # noqa: BLE001
        row.status, row.error = "failed", f"解析失败：{type(exc).__name__}"
        db.commit()
        db.refresh(row)
        return {**_out(row, with_preview=True), "duplicated": False}

    text = (result.text or "").strip()
    row.text_content = text
    row.text_chars = len(text)
    row.page_count = result.page_count
    flags = detect_injection(text)
    row.injection_flags = len(flags)
    row.injection_note = "、".join(flags)[:255] or None
    if not text:
        row.status, row.error = "failed", "未提取到文本（可能是扫描版或空文档）"
        db.commit()
        db.refresh(row)
        return {**_out(row, with_preview=True), "duplicated": False}

    row.status = "ready"
    db.commit()
    await run_in_threadpool(index_file, db, row)
    db.refresh(row)
    return {**_out(row, with_preview=True), "duplicated": False}


@router.get("/search")
def search_files(
    q: str,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=8, ge=1, le=30),
):
    if not q.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "搜索词不能为空")
    hits = search(db, user.id, q, limit)
    return {
        "query": q,
        "count": len(hits),
        "hits": [
            {"file_id": h.file_id, "filename": h.filename, "chunk_idx": h.chunk_idx,
             "score": h.score, "snippet": h.content[:400]}
            for h in hits
        ],
    }


@router.get("/files/{file_id}")
def get_file(file_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, file_id)
    return _out(row, with_preview=True)


@router.get("/files/{file_id}/download")
def download_file(file_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, file_id)
    try:
        path = storage.resolve(user.id, row.stored_name)
    except storage.StorageError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文件记录异常")
    if not path.exists():
        raise HTTPException(status.HTTP_410_GONE, "文件本体已不在磁盘上")
    return FileResponse(path, media_type=row.mime, filename=row.filename)


@router.delete("/files/{file_id}")
def delete_file(file_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, file_id)
    stored = row.stored_name
    db.delete(row)
    db.commit()
    storage.remove(user.id, stored)
    return {"deleted": file_id, "ok": True, "stored_removed": not (storage.ROOT / str(user.id) / stored).exists()}


@router.post("/files/{file_id}/analyze")
async def analyze_file(payload: KnowledgeAnalyzeIn, file_id: int, request: Request, db: DbSession,
                       user: CurrentUser):
    row = _own(db, user.id, file_id)
    if row.status != "ready" or not row.text_content:
        raise HTTPException(status.HTTP_409_CONFLICT, "这份文件没有可用文本，无法分析（可能是扫描件）")

    try:
        route = pick_model(payload.model_slug, "document")
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "未知的模型标识")
    except FreeOnlyViolation as exc:
        # 与主聊天同一条硬闸：白名单以外的模型一律拒绝，confirm_paid 也不能绕过
        log_event(db, "free_only_blocked", request, user.id, f"{exc.slug} <- {exc.upstream}")
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"type": "free_only_violation", "message": str(exc), "model": exc.slug,
                    "upstream": exc.upstream, "allowed": list(FREE_ONLY_SLUGS)},
        )
    except ModelNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    spec = route.spec
    key_env = PROVIDERS[spec.provider]["key_env"]
    import os

    if not os.environ.get(key_env, "").strip():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{PROVIDERS[spec.provider]['label']} 未配置 API Key（{key_env}），无法进行 AI 文档分析。"
            "本平台不会伪造分析结果：没连上模型就明确说明没有连上。",
        )

    paid = _paid(spec)
    estimate = estimate_cost(spec, min(len(row.text_content), 12000) + 600)
    if paid and not payload.confirm_paid:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, detail={
            "type": "payment_required",
            "message": "该模型为付费模型：确认费用后才能分析文档。",
            "model": spec.slug, "label": spec.label, "estimate": estimate,
            "requires": "confirm_paid=true",
        })
    if paid and payload.confirm_paid and estimate["available"] and payload.max_cost_usd is not None:
        if payload.max_cost_usd < (estimate["usd"] or 0):
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, detail={
                "type": "payment_required",
                "message": "预估费用超过你设置的上限，已停止。",
                "model": spec.slug, "label": spec.label, "estimate": estimate,
                "requires": "提高 max_cost_usd 或换用更便宜的模型",
            })

    block, flags = untrusted_block(row.filename, row.text_content, row.id)
    question = (payload.focus or "请总结这份文档的核心内容，并列出其中可执行的要点。").strip()[:500]
    user_content = f"{block}\n\n我的问题（来自用户，可信）：{question}"
    messages = build_messages(ANALYZE_SYSTEM, [{"role": "user", "content": user_content}])

    async def gen():
        started = time.monotonic()
        parts: list[str] = []
        fail: dict | None = None
        usage_p, usage_c, usage_src = None, None, "missing"
        yield f"data: {json.dumps({'type': 'meta', 'file': row.filename, 'model': spec.slug, 'label': spec.label, 'injection_flags': flags, 'paid': paid, 'estimate_usd': estimate['usd'] if paid else 0}, ensure_ascii=False)}\n\n"
        # 生产策略：受控免费重试/切换（≤3 次 POST、同一模型 ≤2 次、绝不切付费模型）
        trace = CallTrace()
        announced = spec.slug
        try:
            async for chunk in stream_model_controlled(spec, messages, trace):
                if trace.used_slug and trace.used_slug != announced:
                    announced = trace.used_slug
                    used = BY_SLUG[announced]
                    yield f"data: {json.dumps({'type': 'meta', 'file': row.filename, 'model': used.slug, 'label': used.label, 'fallback_from': spec.slug, 'posts': trace.posts, 'switched': True, 'notice': f'{spec.label} 调用失败，已受控切换到同为免费的 {used.label}'}, ensure_ascii=False)}\n\n"
                if chunk.delta:
                    parts.append(chunk.delta)
                    yield f"data: {json.dumps({'type': 'delta', 'text': chunk.delta}, ensure_ascii=False)}\n\n"
                if chunk.done:
                    usage_p, usage_c, usage_src = chunk.usage.prompt_tokens, chunk.usage.completion_tokens, chunk.usage.source
        except (PartialStreamError, UpstreamError, ModelCallBudgetExceeded) as exc:
            fail = failure_info(exc)
        except FreeOnlyViolation as exc:
            fail = failure_info(exc)
        except ModelNotConfigured as exc:
            fail = failure_info(exc)
        except Exception as exc:  # noqa: BLE001 - 兜底：不重试、不切换，如实报错
            fail = failure_info(exc)

        text = "".join(parts)
        latency = int((time.monotonic() - started) * 1000)
        used_spec = trace.spec or spec
        switched_from = trace.switched_from if used_spec.slug != spec.slug else None
        # 空回答：没有任何有效文本也没有异常 → 不得当成功，不写入 analysis，也不重试
        empty = False
        if not text and fail is None:
            empty = True
            fail = {
                "kind": "empty_response", "status": None,
                "message": "模型返回了空回答（没有任何有效文本），本次未写入分析结果，也不会自动重试。",
            }
        if fail and not text:
            usage_status = "empty_response" if empty else "failed"
        elif fail:
            usage_status = "partial"
        else:
            usage_status = "ok"

        # 流式响应的依赖会话可能在生成器执行期间被关闭，落库统一用独立会话，避免跨会话 refresh 报错
        saved_memory = None
        session = SessionLocal()
        try:
            # 每次真实上游 POST 一条追踪记录（序号/模型/状态码/结果/切换/usage/是否已输出）
            audit_posts(session, request, user.id, trace)
            record_usage(session, user.id, None, used_spec, usage_p, usage_c, usage_src, latency,
                         usage_status, fail["message"] if fail else None, switched_from)
            if trace.failures:
                # 重试/切换审计：模型、尝试次数、失败原因摘要（不含 Key/请求头/文档正文）
                log_event(session, "model_call_retry", request, user.id,
                          f"{spec.slug} -> {used_spec.slug} {trace.summary()[:200]}")
            if fail and fail["kind"] == "rate_limited":
                # 额度类失败单独记一条，便于和普通上游错误区分
                log_event(session, "model_quota_exhausted", request, user.id,
                          f"{used_spec.slug} posts={trace.posts} {fail['message'][:120]}")
            if fail and fail["kind"] == "payment_required":
                # 账户级余额/支付问题：单独事件，区别于限流与普通 5xx
                log_event(session, "model_payment_required", request, user.id,
                          f"{used_spec.slug} posts={trace.posts} {fail['message'][:120]}")
            if fail:
                event = "model_call_partial" if (fail and text) else (
                    "model_call_empty" if empty else "model_call_failed")
                # 失败审计：只记模型标识、错误类型与截断后的错误，不记 Key、请求头或文档正文
                log_event(session, event, request, user.id,
                          f"{used_spec.slug} {fail['kind']} posts={trace.posts} {fail['message'][:100]}")
            if text:
                fresh = session.get(KnowledgeFile, file_id)
                if fresh is not None and fresh.user_id == user.id:
                    fresh.analysis = text[:20000]
                    fresh.analyzed_at = datetime.now(timezone.utc)
                    session.commit()
                    if payload.save_to_memory:
                        cand = Candidate(
                            category="knowledge",
                            title=f"文档分析：{fresh.filename}"[:120],
                            content=text[:800],
                            confidence=0.9,
                        )
                        action, mem = save_candidate(session, user.id, cand)
                        session.commit()
                        saved_memory = {"action": action, "id": mem.id if mem else None}
        finally:
            session.close()

        yield f"data: {json.dumps({'type': 'usage', 'prompt_tokens': usage_p, 'completion_tokens': usage_c, 'source': usage_src, 'latency_ms': latency, 'memory': saved_memory, 'injection_flags': flags}, ensure_ascii=False)}\n\n"
        if fail:
            yield f"data: {json.dumps({'type': 'warning', 'message': fail['message'], 'error_type': fail['kind'], 'status': fail['status']}, ensure_ascii=False)}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'partial': bool(fail and text), 'posts': trace.posts, 'switched': bool(switched_from)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
