"""逐页构建证据，导出完整 JSONL 与可阅读的三类样本。不调用在线模型。"""
from collections import Counter
import json
from config.settings import report, DATA
from src.ingest.pdf_markdown import extract_pages
from src.ingest.images import extract_images
from src.ingest.chunker import build_chunks

def main():
    pdf = report()
    pages = extract_pages(pdf)
    images = extract_images(pdf, pages, doc_title=pdf.stem)
    chunks = build_chunks(pages, images, doc_name=pdf.name, doc_title=pdf.stem)
    if not chunks or len({c.id for c in chunks}) != len(chunks):
        raise ValueError("证据为空或块编号重复，请检查输入和编号逻辑。")
    if not all(1 <= c.page <= len(pages) for c in chunks):
        raise ValueError("存在超出范围的页码。")
    out = DATA / "chunks"
    out.mkdir(exist_ok=True)
    with (out / "chunks.jsonl").open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")
    print("总块数",len(chunks),dict(Counter(c.type for c in chunks)))
    print("唯一编号",len({c.id for c in chunks}))
    samples = []
    for label, cond in [
        ("正文", lambda c: c.type == "text" and c.page == 21),
        ("表格", lambda c: c.type == "table" and c.page == 21 and "货币资金" in c.text),
        ("图片", lambda c: c.type == "image" and c.page == 75)]:
        c = next((x for x in chunks if cond(x)), None)
        if c is None:
            print("未找到样本",label)
            continue
        print(label, c.id, c.page, c.section)
        samples.append(f"## {label} {c.id}（第 {c.page} 页）\n\n{c.section}\n\n{c.text}")
    (out / "samples.md").write_text("\n\n".join(samples), encoding="utf-8")
    print("已生成 data/chunks/chunks.jsonl 和 samples.md")

if __name__ == "__main__":
    main()
