"""表格修整单元测试：覆盖 <br> 断列、多级表头、无分隔行、跨页续表、超长表拆分。"""

from src.ingest.tables import (
    is_table_line,
    is_valid_header,
    merge_wrapped_cells,
    parse_table,
    render_markdown,
    split_table,
)


def test_merge_wrapped_header_cells():
    """`2025年<br>|末<br>` 应合并为「2025年末」并标记跨两列。"""
    cells = ["项目", "2025年<br>", "末<br>", "2025年<br>", "初<br>", "比重增减"]
    merged = merge_wrapped_cells(cells)
    assert merged[0] == ("项目", 1)
    assert merged[1] == ("2025年末", 2)
    assert merged[2] == ("2025年初", 2)
    assert merged[3] == ("比重增减", 1)


def test_trailing_br_not_merged():
    """`项目<br>|期末余额` 是两列，不能误合并。"""
    merged = merge_wrapped_cells(["项目<br>", "期末余额", "期初余额"])
    assert [m[0] for m in merged] == ["项目", "期末余额", "期初余额"]
    assert all(m[1] == 1 for m in merged)


def test_empty_cell_after_br_not_merged():
    """`拆出资金<br>|||` 后面是空列，不能合并导致列错位。"""
    merged = merge_wrapped_cells(["拆出资金<br>", "", ""], allow_span=False)
    assert len(merged) == 3


def test_parse_two_level_header():
    lines = [
        "|项目|2025年<br>|末<br>|2025年<br>|初<br>|比重增减|",
        "|---|---|---|---|---|---|",
        "||金额|占总资产比例|金额|占总资产比例||",
        "|货币资金|3,238,508,082.40|16.02%|3,536,558,068.47|15.51%|0.51%|",
    ]
    table = parse_table(lines)
    assert table is not None
    assert table.headers == [
        "项目",
        "2025年末 / 金额",
        "2025年末 / 占总资产比例",
        "2025年初 / 金额",
        "2025年初 / 占总资产比例",
        "比重增减",
    ]
    assert table.rows[0][0] == "货币资金"
    assert table.rows[0][1] == "3,238,508,082.40"


def test_parse_without_separator_uses_first_row_as_header():
    """财务报表常见"没有分隔行"的表格。"""
    lines = [
        "|项目|期末余额|期初余额|",
        "|货币资金|3,238,508,082.40|3,536,558,068.47|",
        "|应收账款|3,570,414,100.76|2,334,092,969.51|",
    ]
    table = parse_table(lines)
    assert table.headers == ["项目", "期末余额", "期初余额"]
    assert table.n_rows == 2


def test_cross_page_table_inherits_header():
    """跨页续表的首行是「流动负债：」，应沿用上一张表的表头。"""
    lines = [
        "|流动负债：|||",
        "|短期借款|161,366,359.01|101,638,600.69|",
        "|应付账款|1,000,000.00|900,000.00|",
    ]
    table = parse_table(lines, fallback_headers=["项目", "期末余额", "期初余额"])
    assert table.headers == ["项目", "期末余额", "期初余额"]
    assert table.rows[0][0] == "流动负债："
    assert table.n_rows == 3


def test_toc_pseudo_table_rejected():
    """目录页的单列表格应被丢弃。"""
    lines = [
        "|第一节 重要提示、目录和释义 2|",
        "|---|---|",
        "|第二节 公司简介和主要财务指标 6|",
        "|第三节 管理层讨论与分析 10|",
    ]
    assert parse_table(lines) is None


def test_split_table_repeats_header():
    rows = [[f"指标{i}", str(i * 100), "0.5%"] for i in range(120)]
    table = parse_table(["|项目|金额|比例|", "|---|---|---|"] + [f"|{a}|{b}|{c}|" for a, b, c in rows])
    parts = split_table(table, max_chars=600)
    assert len(parts) > 1
    for part in parts:
        assert part.splitlines()[0].startswith("| 项目 | 金额 | 比例 |")
        assert "---" in part


def test_render_markdown_escapes_pipe():
    md = render_markdown(["项目", "说明"], [["A|B", "含|竖线"]])
    assert "A\\|B" in md and "含\\|竖线" in md


def test_is_valid_header():
    assert is_valid_header(["项目", "期末余额", "期初余额"])
    assert not is_valid_header(["流动负债：", "", ""])
    assert not is_valid_header(["列1", "列2", "列3"])


def test_is_table_line():
    assert is_table_line("| a | b |")
    assert not is_table_line("普通段落 | 不是表格")

if __name__ == "__main__":
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    for name, test in tests:
        test()
        print("PASS", name)
    print("通过", len(tests), "项表格测试")
