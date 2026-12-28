from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import pymupdf4llm

from config.settings import CACHE_DIR, EXPORT_DIR

logger = logging.getLogger(__name__)

# 解析缓存版本号：修改清洗/抽取逻辑时递增，自动失效旧缓存
_CACHE_VERSION = "v2"

# 页码行：单独一行的 1~4 位数字
_PAGE_NO_RE = re.compile(r"^\s*\d{1,4}\s*$")
# 目录点引导线：「第一节 重要提示...... 2」
_DOT_LEADER_RE = re.compile(r"[.·…]{6,}")
# 勾选框噪声：「□适用 ☑不适用」
_CHECKBOX_RE = re.compile(r"^[□☑☐√✓■\s]*(适用|不适用|是|否)[\s□☑☐√✓■]*$")
# 纯分隔线 / 空标题
_EMPTY_HEADING_RE = re.compile(r"^#{1,6}\s*$")
# 多空格
_MULTI_SPACE_RE = re.compile(r"[ \t\u3000]{2,}")
# pymupdf4llm 会把图片 OCR 结果包在注释里：<!-- Start of picture text --> … <!-- End of picture text -->
_PICTURE_TEXT_RE = re.compile(
    r"<!--\s*Start of picture text\s*-->(.*?)<!--\s*End of picture text\s*-->", re.S | re.I
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def _split_picture_texts(md: str) -> tuple[str, list[str]]:
    """把 Markdown 里的"图片文字"注释块抽出来，返回（剩余正文, 图片文字列表）。

    解析器装了 RapidOCR 时会自动对图片做文字识别，并塞进 HTML 注释。
    注释块对 LLM 是噪声、对检索却是宝贵信息，因此抽出来单独成块。
    """
    texts: list[str] = []
    for match in _PICTURE_TEXT_RE.finditer(md):
        body = re.sub(r"<br\s*/?>", " ", match.group(1), flags=re.I)
        body = " ".join(body.split())
        if body:
            texts.append(body)
    md = _PICTURE_TEXT_RE.sub("", md)
    md = _HTML_COMMENT_RE.sub("", md)
    return md, texts


@dataclass
class PageContent:
    """单页解析结果。"""

    page_number: int
    markdown: str
    plain_text: str
    images: list[dict] = field(default_factory=list)
    picture_texts: list[str] = field(default_factory=list)


def _file_fingerprint(path: Path) -> str:
    """文件指纹：大小 + 首尾 1MB 的哈希，比全文件 MD5 快且足够区分版本。"""
    size = path.stat().st_size
    hasher = hashlib.md5(str(size).encode())
    with path.open("rb") as fh:
        hasher.update(fh.read(1024 * 1024))
        if size > 2 * 1024 * 1024:
            fh.seek(-1024 * 1024, io.SEEK_END)
            hasher.update(fh.read(1024 * 1024))
    return hasher.hexdigest()[:12]


def _normalize_for_counter(line: str) -> str:
    return _MULTI_SPACE_RE.sub(" ", line.strip()).strip("*# ").strip()


def _detect_boilerplate(pages_md: list[str]) -> set[str]:
    """识别在多数页面重复出现的"运行页眉/页脚"。

    年报每页顶部都是「XX公司 2025 年年度报告全文」，属于高重复低信息文本，
    留在索引里会污染检索（用户问什么都能召回它）。这里用页频次统计自动发现，
    不依赖具体公司名称，换任何年报都能自适应。
    """
    counter: dict[str, int] = {}
    for md in pages_md:
        seen: set[str] = set()
        for line in md.splitlines():
            key = _normalize_for_counter(line)
            if 4 <= len(key) <= 60 and key not in seen:
                seen.add(key)
                counter[key] = counter.get(key, 0) + 1

    total = max(len(pages_md), 1)
    threshold = max(3, int(total * 0.15))
    boilerplate = {line for line, cnt in counter.items() if cnt >= threshold}
    # 页眉常带页码或空格差异，补充"相似度归并"：包含关系也算
    extra: set[str] = set()
    for line, cnt in counter.items():
        if cnt < threshold:
            continue
        for other in boilerplate:
            if line != other and line in other:
                extra.add(line)
    boilerplate |= extra
    logger.info("识别到 %d 条重复页眉/页脚模板", len(boilerplate))
    return boilerplate


def clean_page_markdown(md: str, boilerplate: set[str]) -> str:
    """清洗单页 Markdown：去页眉页脚、页码、目录点线、勾选框噪声。"""
    kept: list[str] = []
    for raw in md.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            kept.append("")
            continue
        if _PAGE_NO_RE.match(stripped):
            continue
        if _EMPTY_HEADING_RE.match(stripped):
            continue
        if _CHECKBOX_RE.match(stripped):
            continue
        if _DOT_LEADER_RE.search(stripped):
            continue
        if _normalize_for_counter(stripped) in boilerplate:
            continue
        kept.append(line)

    text = "\n".join(kept)
    # 压缩 3 个以上连续空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _plain_text_pages(doc: pymupdf.Document) -> list[str]:
    """提取纯文本页（用于图注定位、OCR 兜底，不参与建模）。"""
    return [page.get_text("text") for page in doc]


def extract_pages(pdf_path: str | Path, use_cache: bool = True) -> list[PageContent]:
    """把 PDF 解析为「分页 Markdown + 纯文本 + 图片清单」。

    Args:
        pdf_path: PDF 路径。
        use_cache: 命中缓存时直接返回（解析 210 页约需 80 秒，缓存很关键）。

    Returns:
        按页码升序排列的 :class:`PageContent` 列表。
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    fingerprint = _file_fingerprint(pdf_path)
    cache_file = CACHE_DIR / f"{pdf_path.stem}.{fingerprint}.{_CACHE_VERSION}.pages.json"
    if use_cache and cache_file.exists():
        try:
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            pages = [
                PageContent(
                    page_number=item["page_number"],
                    markdown=item["markdown"],
                    plain_text=item["plain_text"],
                    images=item.get("images", []),
                    picture_texts=item.get("picture_texts", []),
                )
                for item in payload["pages"]
            ]
            logger.info("命中解析缓存 %s（%d 页）", cache_file.name, len(pages))
            return pages
        except Exception as exc:  # 缓存损坏则重算
            logger.warning("解析缓存不可用，重新解析: %s", exc)

    logger.info("开始解析 PDF: %s", pdf_path.name)
    # pymupdf4llm 会在 stdout 打印版面模型日志，且子线程告警，这里统一静音
    with contextlib.redirect_stdout(io.StringIO()):
        chunks = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True)

    with pymupdf.open(str(pdf_path)) as doc:
        plain_pages = _plain_text_pages(doc)
        images_by_page: dict[int, list[dict]] = {}
        for page in doc:
            infos = page.get_image_info(xrefs=True)
            if infos:
                images_by_page[page.number + 1] = [
                    {
                        "xref": info.get("xref", 0),
                        "bbox": [round(v, 2) for v in info["bbox"]],
                        "width": int(info.get("width") or 0),
                        "height": int(info.get("height") or 0),
                        "page_width": round(page.rect.width, 2),
                        "page_height": round(page.rect.height, 2),
                    }
                    for info in infos
                ]

    raw_markdown: list[str] = []
    page_numbers: list[int] = []
    for item in chunks:
        text = item.get("text", "") or ""
        raw_markdown.append(text)
        page_numbers.append(int(item["metadata"].get("page_number", len(page_numbers) + 1)))

    boilerplate = _detect_boilerplate(raw_markdown)

    pages: list[PageContent] = []
    for idx, md in enumerate(raw_markdown):
        page_no = page_numbers[idx]
        md_without_pictures, picture_texts = _split_picture_texts(md)
        pages.append(
            PageContent(
                page_number=page_no,
                markdown=clean_page_markdown(md_without_pictures, boilerplate),
                plain_text=plain_pages[page_no - 1] if page_no - 1 < len(plain_pages) else "",
                images=images_by_page.get(page_no, []),
                picture_texts=picture_texts,
            )
        )

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(
            {
                "source": str(pdf_path),
                "page_count": len(pages),
                "boilerplate": sorted(boilerplate),
                "pages": [p.__dict__ for p in pages],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 同时导出一份人可读的 Markdown，便于课程演示与人工核对
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    export_file = EXPORT_DIR / f"{pdf_path.stem}.md"
    with export_file.open("w", encoding="utf-8") as fh:
        fh.write(f"<!-- 由 src/ingest/pdf_markdown.py 自动生成：{pdf_path.name} -->\n\n")
        for page in pages:
            fh.write(f"\n\n<!-- ===== 第 {page.page_number} 页 ===== -->\n\n")
            fh.write(page.markdown)

    total_chars = sum(len(p.markdown) for p in pages)
    logger.info(
        "解析完成：%d 页，Markdown %d 字符，图片 %d 张，导出 %s",
        len(pages),
        total_chars,
        sum(len(p.images) for p in pages),
        export_file.name,
    )
    return pages
