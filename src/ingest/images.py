from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from config.settings import (
    ENABLE_IMAGE_OCR,
    IMAGE_DIR,
    MIN_IMAGE_AREA_RATIO,
    MIN_IMAGE_SIDE,
    MIN_OCR_CHARS,
    OCR_MIN_SCORE,
)

logger = logging.getLogger(__name__)

_CAPTION_RE = re.compile(r"^(图|表)\s*[\d一二三四五六七八九十]+")
_CAPTION_HINT_RE = re.compile(r"(图|示意|结构图|趋势图|分布图|架构图|流程图)")
_COMPANY_RE = re.compile(r"(股份有限公司|有限公司|集团)")


@dataclass
class ImageArtifact:
    """一张被保留/被过滤的图片记录。"""

    page: int
    index: int
    bbox: list[float]
    width: int
    height: int
    xref: int = 0
    kind: str = "unknown"  # logo / decoration / icon / text_image / graphic
    caption: str = ""
    ocr_text: str = ""
    ocr_source: str = ""
    saved_path: str = ""
    skipped_reason: str = ""

    @property
    def image_id(self) -> str:
        return f"p{self.page}-img{self.index}"

    @property
    def kept(self) -> bool:
        return not self.skipped_reason

    def to_dict(self) -> dict:
        return {
            "image_id": self.image_id,
            "page": self.page,
            "bbox": self.bbox,
            "width": self.width,
            "height": self.height,
            "kind": self.kind,
            "caption": self.caption,
            "ocr_text": self.ocr_text,
            "ocr_source": self.ocr_source,
            "saved_path": self.saved_path,
            "skipped_reason": self.skipped_reason,
        }


# ============================================================
# OCR（懒加载、可降级）
# ============================================================

_ocr_engine = None
_ocr_tried = False


def _get_ocr():
    global _ocr_engine, _ocr_tried
    if _ocr_tried:
        return _ocr_engine
    _ocr_tried = True
    if not ENABLE_IMAGE_OCR:
        logger.info("配置关闭了图片 OCR（ENABLE_IMAGE_OCR=0）")
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR

        _ocr_engine = RapidOCR()
        logger.info("RapidOCR 初始化成功，图片将做本地文字化")
    except Exception as exc:  # 未安装或模型缺失时静默降级
        logger.warning("OCR 不可用，图片仅登记位置: %s", exc)
        _ocr_engine = None
    return _ocr_engine


def _ocr_png(png_bytes: bytes) -> str:
    """对 PNG 字节做 OCR，返回按行拼接的文本。"""
    engine = _get_ocr()
    if engine is None:
        return ""
    try:
        import io

        import numpy as np
        from PIL import Image

        image = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        result, _ = engine(np.array(image))
        if not result:
            return ""
        texts: list[str] = []
        for item in result:
            # RapidOCR 返回 [bbox, text, score]
            if len(item) >= 3 and float(item[2]) >= OCR_MIN_SCORE:
                value = str(item[1]).strip()
                if value:
                    texts.append(value)
        return " ".join(texts)
    except Exception as exc:
        logger.warning("OCR 失败: %s", exc)
        return ""


# ============================================================
# 图注定位
# ============================================================

def _find_caption(page: pymupdf.Page, bbox: list[float]) -> str:
    """在图片下方/上方找图注（"图 3 xxx" 或含"结构图/趋势图"的短句）。"""
    try:
        blocks = page.get_text("blocks")
    except Exception:
        return ""

    x0, y0, x1, y1 = bbox
    below: list[tuple[float, str]] = []
    above: list[tuple[float, str]] = []
    for block in blocks:
        if len(block) < 5:
            continue
        bx0, by0, bx1, by1, text = block[0], block[1], block[2], block[3], str(block[4])
        text = " ".join(text.split())
        if not text or len(text) > 80:
            continue
        # 水平方向需要与图片有交集
        if bx1 < x0 - 5 or bx0 > x1 + 5:
            continue
        if 0 <= by0 - y1 <= 40:
            below.append((by0 - y1, text))
        elif 0 <= y0 - by1 <= 120:
            above.append((y0 - by1, text))

    for _, text in sorted(below) + sorted(above):
        if _CAPTION_RE.match(text) or (_CAPTION_HINT_RE.search(text) and len(text) <= 40):
            return text
    return ""


# ============================================================
# 主流程
# ============================================================

def _is_cover_logo(page_no: int, bbox: list[float], page_w: float, page_h: float) -> bool:
    """封面顶部、宽扁的图片基本是 logo。"""
    if page_no != 1:
        return False
    x0, y0, x1, y1 = bbox
    if y0 > page_h * 0.3:
        return False
    w, h = max(x1 - x0, 1), max(y1 - y0, 1)
    return (w / h) >= 1.5 or (h / page_h) > 0.2


def extract_images(pdf_path: str | Path, pages_meta: list, doc_title: str = "") -> list[ImageArtifact]:
    """扫描 PDF 中的图片，完成过滤、裁剪、OCR 与图注绑定。

    Args:
        pdf_path: PDF 路径。
        pages_meta: :class:`PageContent` 列表（用其 page_number 与 images 信息）。
        doc_title: 公司/文档名，用于识别 logo 文字。

    Returns:
        全部图片记录（含被过滤的，便于审计）。
    """
    pdf_path = Path(pdf_path)
    artifacts: list[ImageArtifact] = []
    save_dir = IMAGE_DIR / pdf_path.stem
    seen_xrefs: set[int] = set()

    with pymupdf.open(str(pdf_path)) as doc:
        for page_meta in pages_meta:
            if not page_meta.images:
                continue
            page_no = page_meta.page_number
            page = doc[page_no - 1]
            page_w, page_h = page.rect.width, page.rect.height
            page_area = max(page_w * page_h, 1)

            for idx, info in enumerate(page_meta.images, start=1):
                bbox = info["bbox"]
                disp_w = max(bbox[2] - bbox[0], 1)
                disp_h = max(bbox[3] - bbox[1], 1)
                artifact = ImageArtifact(
                    page=page_no,
                    index=idx,
                    bbox=bbox,
                    width=int(disp_w),
                    height=int(disp_h),
                    xref=int(info.get("xref") or 0),
                )

                if artifact.xref and artifact.xref in seen_xrefs:
                    artifact.kind = "decoration"
                    artifact.skipped_reason = "重复出现的同一图片（页眉 logo 等）"
                    artifacts.append(artifact)
                    continue
                if min(disp_w, disp_h) < MIN_IMAGE_SIDE:
                    artifact.kind = "icon"
                    artifact.skipped_reason = f"尺寸过小（{int(disp_w)}×{int(disp_h)}）"
                    artifacts.append(artifact)
                    continue
                if disp_w * disp_h / page_area < MIN_IMAGE_AREA_RATIO:
                    artifact.kind = "decoration"
                    artifact.skipped_reason = "面积占比过小，判定为装饰元素"
                    artifacts.append(artifact)
                    continue
                if _is_cover_logo(page_no, bbox, page_w, page_h):
                    artifact.kind = "logo"
                    artifact.skipped_reason = "封面顶部宽扁图形，判定为公司 logo"
                    artifacts.append(artifact)
                    continue

                # 保留：裁剪 → 存档 → OCR → 图注
                artifact.caption = _find_caption(page, bbox)
                try:
                    clip = pymupdf.Rect(bbox)
                    pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(2, 2), alpha=False)
                    png = pix.tobytes("png")
                    save_dir.mkdir(parents=True, exist_ok=True)
                    out_file = save_dir / f"p{page_no}_{idx}.png"
                    out_file.write_bytes(png)
                    artifact.saved_path = str(out_file.relative_to(IMAGE_DIR.parent))

                    # 优先复用 PDF 解析阶段（pymupdf4llm）已做的图片 OCR，避免重复计算
                    parser_text = " ".join(page_meta.picture_texts).strip()
                    if len(parser_text) >= MIN_OCR_CHARS:
                        artifact.ocr_text = parser_text
                        artifact.ocr_source = "pdf-parser"
                    else:
                        artifact.ocr_text = _ocr_png(png)
                        artifact.ocr_source = "rapidocr" if artifact.ocr_text else ""
                except Exception as exc:
                    logger.warning("第 %d 页第 %d 张图处理失败: %s", page_no, idx, exc)
                    artifact.kind = "graphic"
                    artifacts.append(artifact)
                    continue

                ocr_text = artifact.ocr_text.strip()
                if len(ocr_text) >= MIN_OCR_CHARS and not (
                    doc_title and len(ocr_text) < 20 and doc_title in ocr_text
                ):
                    artifact.kind = "text_image"
                else:
                    artifact.kind = "graphic"
                if artifact.xref:
                    seen_xrefs.add(artifact.xref)
                artifacts.append(artifact)

    kept = [a for a in artifacts if a.kept]
    logger.info("图片处理完成：共 %d 张，有效 %d 张，剔除 %d 张", len(artifacts), len(kept), len(artifacts) - len(kept))
    return artifacts


def image_note(artifact: ImageArtifact) -> str:
    """把图片转成可入库检索的一段文字说明。"""
    title = artifact.caption or "（未识别到图注）"
    parts = [f"【图表索引】第 {artifact.page} 页 {title}"]
    if artifact.ocr_text:
        parts.append(f"图内文字（OCR 识别）：{artifact.ocr_text}")
    else:
        parts.append("该图为非文字图形（如柱状图、流程图），图内不含可识别文字。")
    if artifact.saved_path:
        parts.append(f"原图存档：{artifact.saved_path}")
    parts.append("回答涉及此图时，请以页码定位原文核对，不要臆测图形内容。")
    return "\n".join(parts)


def summarize_images(artifacts: list[ImageArtifact]) -> dict:
    """统计图片处理结果，写入索引 meta 与 /api/stats。"""
    return {
        "total": len(artifacts),
        "kept": sum(1 for a in artifacts if a.kept),
        "skipped": sum(1 for a in artifacts if not a.kept),
        "ocr_indexed": sum(1 for a in artifacts if a.kind == "text_image"),
        "details": [a.to_dict() for a in artifacts],
    }
