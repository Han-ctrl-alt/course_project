from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from config.settings import CHUNK_OVERLAP, CHUNK_SIZE, MIN_CHUNK_SIZE
from src.ingest.images import ImageArtifact, image_note
from src.ingest.tables import is_table_line, is_valid_header, parse_table, split_table, table_to_text

logger = logging.getLogger(__name__)

_HEADING_RE = re.compile(r"^(#{1,6})\s*(.+?)\s*$")
_BOLD_ONLY_RE = re.compile(r"[*_]{1,3}")
_CAPTION_MAX_LEN = 80
_CN_NUM = "一二三四五六七八九十百零"
_TOP_SECTION_RE = re.compile(rf"^第[{_CN_NUM}\d]+[节章]")
_SECOND_RE = re.compile(rf"^[{_CN_NUM}]+、")
_THIRD_RE = re.compile(rf"^（[{_CN_NUM}]+）|^\d+[、.]")
_CHECKBOX_HEAD_RE = re.compile(r"^[□☑☐√✓\s]*(适用|不适用|是|否)[\s□☑☐√✓]*$")
_IMG_REF_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")


def _infer_level(md_level: int, title: str) -> int:
    """按中文年报的编号习惯推断真实层级。

    解析器给出的 ``#`` 数量与中文编号常常不一致（"第X节"是 ``###``，
    "一、"是 ``####``，而"目 录"是 ``##``）。若直接信任 Markdown 层级，
    目录页的"备查文件目录"会一直挂在后面所有章节前面。这里按编号语义归一化：
    第X节 → 1；一、 → 2；（一）/1、 → 3；其他按 Markdown 层级下移一级。
    """
    if _TOP_SECTION_RE.match(title):
        return 1
    if _SECOND_RE.match(title):
        return 2
    if _THIRD_RE.match(title):
        return 3
    return max(1, md_level - 1)


@dataclass
class Chunk:
    """一个可检索的证据块。"""

    id: str
    doc: str
    page: int
    section: str
    type: str  # text | table | image
    text: str
    embed_text: str
    caption: str = ""
    context: str = ""
    page_end: int | None = None
    table_id: str = ""
    image_id: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "doc": self.doc,
            "page": self.page,
            "page_end": self.page_end,
            "section": self.section,
            "type": self.type,
            "text": self.text,
            "embed_text": self.embed_text,
            "caption": self.caption,
            "context": self.context,
            "table_id": self.table_id,
            "image_id": self.image_id,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Chunk":
        known = {k: data.get(k) for k in cls.__dataclass_fields__ if k in data}
        return cls(**known)

    def citation(self) -> str:
        """人类可读的引用串，例如「分众传媒2025年年度报告.pdf 第21页 · 表」。"""
        label = {"table": "表格", "image": "图表"}.get(self.type, "正文")
        return f"{self.doc} 第{self.page}页 · {label}"


def _clean_heading(text: str) -> str:
    text = _BOLD_ONLY_RE.sub("", text)
    text = text.replace("\\", "")
    return " ".join(text.split()).strip(" ：:")


def _clean_inline(text: str) -> str:
    """清理正文行内的 Markdown 残留：``**80** `%` `` → ``80 %``。"""
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    text = _BOLD_ONLY_RE.sub("", text)
    text = text.replace("`", "").replace("\\|", "|")
    text = re.sub(r"\s+([%％、，。；：])", r"\1", text)
    return " ".join(text.split()) if len(text) < 120 else text.strip()


def _normalize_section(level: int, title: str, stack: dict[int, str]) -> str:
    """维护标题栈，返回当前完整章节路径。"""
    for depth in [d for d in stack if d >= level]:
        stack.pop(depth, None)
    stack[level] = title
    ordered = [stack[d] for d in sorted(stack)]
    if len(ordered) > 3:  # 太深的层级对检索帮助不大，截断保持简洁
        ordered = ordered[:2] + ordered[-1:]
    return " > ".join(ordered)


def _split_long_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """按中文标点把长段切成不超过 size 的片段，相邻片段保留 overlap 字符。"""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []

    sentences = re.split(r"(?<=[。！？；!?;])", text)
    chunks: list[str] = []
    buffer = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(buffer) + len(sentence) <= size:
            buffer += sentence
            continue
        if buffer:
            chunks.append(buffer.strip())
        # 单句仍然超长：按逗号再切，最后按字符兜底
        if len(sentence) > size:
            pieces = re.split(r"(?<=[，,、])", sentence)
            piece_buf = ""
            for piece in pieces:
                if len(piece_buf) + len(piece) <= size:
                    piece_buf += piece
                else:
                    if piece_buf:
                        chunks.append(piece_buf.strip())
                    while len(piece) > size:
                        chunks.append(piece[:size])
                        piece = piece[size - overlap :]
                    piece_buf = piece
            buffer = piece_buf
        else:
            buffer = sentence
    if buffer.strip():
        chunks.append(buffer.strip())

    if overlap <= 0 or len(chunks) <= 1:
        return chunks
    # 用上一块尾部作为下一块前缀，保证跨块语义连续
    stitched: list[str] = [chunks[0]]
    for prev, cur in zip(chunks, chunks[1:]):
        tail = prev[-overlap:]
        stitched.append((tail + cur).strip())
    return stitched


def _merge_paragraphs(paragraphs: list[str], size: int) -> list[str]:
    """把连续短段落合并到接近 size，避免产生大量碎片块。"""
    merged: list[str] = []
    buffer = ""
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if not buffer:
            buffer = para
        elif len(buffer) + len(para) + 1 <= size:
            buffer += "\n" + para
        else:
            merged.append(buffer)
            buffer = para
    if buffer:
        merged.append(buffer)
    return merged


def build_chunks(pages: list, images: list[ImageArtifact], doc_name: str, doc_title: str = "") -> list[Chunk]:
    """把解析后的页面与图片切成证据块。

    Args:
        pages: :class:`PageContent` 列表。
        images: :class:`ImageArtifact` 列表。
        doc_name: 文件名（写入元数据并用于引用）。
        doc_title: 文档标题（公司名 + 年度），用于给块补充上下文。

    Returns:
        按文档顺序排列的 :class:`Chunk` 列表。
    """
    chunks: list[Chunk] = []
    heading_stack: dict[int, str] = {}
    section = "正文"
    table_seq = 0
    counter = 0
    last_headers: list[str] = []  # 跨页续表时继承上一张表的表头

    for page in pages:
        page_no = page.page_number
        lines = page.markdown.splitlines()
        pending_paragraphs: list[str] = []
        last_paragraph = ""
        idx = 0

        def flush_text(min_size: int = MIN_CHUNK_SIZE) -> None:
            nonlocal counter, pending_paragraphs
            if not pending_paragraphs:
                return
            for piece in _merge_paragraphs(pending_paragraphs, CHUNK_SIZE):
                for sub in _split_long_text(piece):
                    body = sub.strip()
                    if len(body) < min_size:
                        continue
                    counter += 1
                    chunks.append(
                        Chunk(
                            id=f"c{counter:05d}",
                            doc=doc_name,
                            page=page_no,
                            section=section,
                            type="text",
                            text=body,
                            embed_text=f"{section}\n{body}" if section != "正文" else body,
                            extra={"title": doc_title},
                        )
                    )
            pending_paragraphs = []

        while idx < len(lines):
            line = lines[idx]
            stripped = line.strip()

            # ---- 标题 ----
            heading = _HEADING_RE.match(stripped)
            if heading:
                flush_text()
                md_level = len(heading.group(1))
                title = _clean_heading(heading.group(2))
                # "□是 否" 之类的勾选项不是标题，跳过以免污染章节路径
                if title and not _CHECKBOX_HEAD_RE.match(title):
                    level = _infer_level(md_level, title)
                    if _TOP_SECTION_RE.match(title):
                        heading_stack.clear()
                    section = _normalize_section(level, title, heading_stack)
                    last_paragraph = ""
                idx += 1
                continue

            # ---- 表格 ----
            if is_table_line(stripped):
                flush_text()
                block_lines: list[str] = []
                while idx < len(lines) and is_table_line(lines[idx].strip()):
                    block_lines.append(lines[idx].strip())
                    idx += 1

                caption = ""
                if last_paragraph and len(last_paragraph) <= _CAPTION_MAX_LEN and re.search(
                    r"(表\s*\d|单位[:：]|情况|明细|构成)", last_paragraph
                ):
                    caption = _clean_inline(last_paragraph)
                table = parse_table(block_lines, caption=caption, fallback_headers=last_headers or None)
                if table is None:
                    continue
                if is_valid_header(table.headers):
                    last_headers = table.headers
                table_seq += 1
                table_id = f"{doc_name}-t{table_seq:03d}"
                parts = split_table(table)
                for part_no, part_md in enumerate(parts, start=1):
                    counter += 1
                    suffix = f"（第{part_no}/{len(parts)}段）" if len(parts) > 1 else ""
                    header_line = f"表：{caption}{suffix}" if caption else f"表格{suffix}"
                    display = f"{header_line}\n{part_md}" if header_line.strip() else part_md
                    linear = table_to_text(table)
                    chunks.append(
                        Chunk(
                            id=f"c{counter:05d}",
                            doc=doc_name,
                            page=page_no,
                            section=section,
                            type="table",
                            text=display,
                            embed_text=f"{section}\n{caption}\n{part_md}\n{linear}",
                            caption=caption,
                            context=last_paragraph[:300],
                            table_id=table_id,
                            extra={"part": part_no, "parts": len(parts), "rows": table.n_rows},
                        )
                    )
                continue

            # ---- 图片引用（Markdown 图片语法，pymupdf4llm 偶尔会输出） ----
            if _IMG_REF_RE.search(stripped):
                stripped = _IMG_REF_RE.sub("", stripped).strip()
                if not stripped:
                    idx += 1
                    continue

            # ---- 空行 / 正文 ----
            if not stripped:
                flush_text()
            else:
                pending_paragraphs.append(_clean_inline(stripped))
                last_paragraph = _clean_inline(stripped)
            idx += 1

        flush_text()

    # 图片块：放在对应页正文之后（按页排序插入更自然，这里统一追加再排序）
    for art in images:
        if not art.kept:
            continue
        counter += 1
        note = image_note(art)
        chunks.append(
            Chunk(
                id=f"c{counter:05d}",
                doc=doc_name,
                page=art.page,
                section="图表",
                type="image",
                text=note,
                embed_text=f"{art.caption}\n{art.ocr_text}",
                caption=art.caption,
                image_id=art.image_id,
                extra={"saved_path": art.saved_path, "ocr": bool(art.ocr_text)},
            )
        )

    chunks.sort(key=lambda c: (c.page, c.type != "text", c.id))
    # 重新编号，保证 id 与顺序一致
    for order, chunk in enumerate(chunks, start=1):
        chunk.id = f"c{order:05d}"

    stats = {
        "total": len(chunks),
        "text": sum(1 for c in chunks if c.type == "text"),
        "table": sum(1 for c in chunks if c.type == "table"),
        "image": sum(1 for c in chunks if c.type == "image"),
    }
    logger.info("切块完成：%s", stats)
    return chunks
