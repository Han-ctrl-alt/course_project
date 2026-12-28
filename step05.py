"""检查年报图片。--rapid 强制用 RapidOCR 读取裁剪图，不修改分页缓存。"""
import json
import sys
from config.settings import report, IMAGE_DIR
from src.ingest.pdf_markdown import extract_pages
from src.ingest.images import extract_images

def main():
    pdf = report()
    pages = extract_pages(pdf)
    if "--rapid" in sys.argv:
        for page in pages:
            page.picture_texts = []
    records = extract_images(pdf, pages, doc_title=pdf.stem)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    for item in records:
        print("第", item.page, "页", item.kind, item.skipped_reason or item.saved_path)
        if item.kept:
            print("图注", item.caption or "未找到")
            print("文字来源", item.ocr_source or "无")
            print("识别文字", item.ocr_text or "未识别，请回看原图")
    print("候选", len(records), "保留", sum(a.kept for a in records))
    name = "rapid.json" if "--rapid" in sys.argv else "review.json"
    (IMAGE_DIR / name).write_text(json.dumps([a.to_dict() for a in records],
        ensure_ascii=False, indent=2), encoding="utf-8")
    print("记录", name)

if __name__ == "__main__":
    main()
