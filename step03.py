"""在 arqa_work 运行。加 --fresh 可忽略旧缓存，重新解析。"""
import sys
from config.settings import report, EXPORT_DIR
from src.ingest.pdf_markdown import extract_pages

def main():
    pdf = report()
    md = EXPORT_DIR / (pdf.stem + ".md")
    print("正在解析", pdf.name, flush=True)
    pages = extract_pages(pdf, use_cache=md.exists() and "--fresh" not in sys.argv)
    if len(pages) != 210:
        raise SystemExit(f"读到 {len(pages)} 页，请检查是否为指定的 210 页年报。")
    p = pages[20]
    print("总页数", len(pages), "抽查页", p.page_number)
    print("图片候选", sum(len(x.images) for x in pages))
    print("分页文件", md.name)
    (EXPORT_DIR / "plain21.txt").write_text(p.plain_text, encoding="utf-8")
    (EXPORT_DIR / "page21.md").write_text(p.markdown, encoding="utf-8")
    print("对照文件 data/markdown/plain21.txt 和 page21.md")
if __name__ == "__main__":
    main()
