"""从第 21 页取出包含货币资金的连续表格。源 Markdown 始终保留。"""
from config.settings import EXPORT_DIR
from src.ingest.tables import is_table_line, parse_table, split_table, table_to_text

def read_table():
    path = EXPORT_DIR / "page21.md"
    if not path.exists():
        raise SystemExit("请先在 arqa_work 中执行 step03.py。")
    group = []
    # 最后补一空行，使页尾的表格也能被处理。
    for line in path.read_text(encoding="utf-8").splitlines() + [""]:
        if is_table_line(line.strip()):
            group.append(line.strip())
            continue
        if any("货币资金" in row for row in group):
            table = parse_table(group)
            if table:
                return table
        group = []
    raise SystemExit("未定位到第 21 页的货币资金表，请核对 page21.md 和原 PDF。")

def main():
    table = read_table()
    parts = split_table(table)
    output = EXPORT_DIR / "table21.md"
    output.write_text("\n\n".join(parts), encoding="utf-8")
    print("表头", table.headers)
    print("数据行", table.n_rows, "分段", len(parts))
    print(table_to_text(table).splitlines()[0])
    print("修复结果", output.name)
    if "2025年末 / 占总资产比例" not in table.headers:
        print("注意：表头与基准不同，请检查解析器版本及原始表头。")

if __name__ == "__main__":
    main()
