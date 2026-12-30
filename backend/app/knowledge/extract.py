"""文本抽取：PDF / DOCX / XLSX / TXT / MD / CSV。

只做"把内容读出来"这一件事；不做任何指令解释，抽取结果一律当成不可信数据。
"""

import csv
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 20 * 1024 * 1024      # 单文件 20MB
MAX_TEXT_CHARS = 200_000               # 入库文本上限，避免把库撑爆
MAX_PDF_PAGES = 300
MAX_ROWS = 5_000

# OOXML(.docx/.xlsx) 本质是 zip：几十 KB 的压缩包可以解开成几个 GB。
# 解析前先看目录，超过总解压体积、单条解压体积或压缩比就直接拒绝。
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_ZIP_ENTRIES = 5_000
MAX_COMPRESSION_RATIO = 120

ALLOWED_EXT = {".pdf", ".docx", ".xlsx", ".txt", ".md", ".markdown", ".csv"}
EXT_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
}


class ExtractError(Exception):
    pass


@dataclass
class ExtractResult:
    text: str
    page_count: int | None = None
    truncated: bool = False


def sniff_ok(ext: str, head: bytes) -> bool:
    """按文件头做二次校验，防止把 .exe 改名成 .pdf 混进来。"""
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in (".docx", ".xlsx"):
        return head.startswith(b"PK\x03\x04")
    if ext in (".txt", ".md", ".markdown", ".csv"):
        return b"\x00" not in head[:2048]
    return False


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def guard_ooxml(path: Path) -> None:
    """解析 .docx/.xlsx 之前的压缩炸弹检查：只看 zip 目录，不解压任何内容。"""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise ExtractError("文件不是一个有效的 Office 文档（压缩包结构损坏）") from exc
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ExtractError(f"文档内部条目过多（{len(infos)} 个），为安全起见拒绝解析")
    total_raw = sum(max(i.file_size, 0) for i in infos)
    total_packed = sum(max(i.compress_size, 1) for i in infos)
    if total_raw > MAX_UNCOMPRESSED_BYTES:
        raise ExtractError(
            f"文档解压后约 {total_raw // (1024 * 1024)}MB，超过安全上限"
            f"（{MAX_UNCOMPRESSED_BYTES // (1024 * 1024)}MB），疑似压缩炸弹，已拒绝解析"
        )
    if total_raw / total_packed > MAX_COMPRESSION_RATIO:
        raise ExtractError(
            f"文档压缩比异常（{total_raw / total_packed:.0f}:1），疑似压缩炸弹，已拒绝解析"
        )


def _clip(text: str) -> ExtractResult:
    if len(text) <= MAX_TEXT_CHARS:
        return ExtractResult(text=text, truncated=False)
    return ExtractResult(text=text[:MAX_TEXT_CHARS], truncated=True)


def extract(path: Path, ext: str) -> ExtractResult:
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise ExtractError(f"PDF 已加密，无法读取：{exc}") from exc
        pages = reader.pages[:MAX_PDF_PAGES]
        parts: list[str] = []
        for i, page in enumerate(pages, start=1):
            try:
                parts.append(page.extract_text() or "")
            except Exception:  # 单页坏了不影响其它页
                continue
        text = "\n".join(parts)
        result = _clip(text)
        result.page_count = len(reader.pages)
        return result

    if ext == ".docx":
        from docx import Document

        guard_ooxml(path)
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        return _clip("\n".join(parts))

    if ext == ".xlsx":
        from openpyxl import load_workbook

        guard_ooxml(path)
        wb = load_workbook(str(path), read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"# 工作表：{ws.title}")
            for n, row in enumerate(ws.iter_rows(values_only=True)):
                if n >= MAX_ROWS:
                    parts.append("（行数过多，已截断）")
                    break
                cells = ["" if c is None else str(c) for c in row]
                if any(x.strip() for x in cells):
                    parts.append(" | ".join(cells))
        wb.close()
        return _clip("\n".join(parts))

    # txt / md / csv
    raw = path.read_bytes()
    text = _decode(raw)
    if ext == ".csv":
        rows = list(csv.reader(io.StringIO(text)))
        lines = []
        for n, row in enumerate(rows):
            if n >= MAX_ROWS:
                lines.append("（行数过多，已截断）")
                break
            lines.append(" | ".join(cell.strip() for cell in row))
        return _clip("\n".join(lines))
    return _clip(text)
