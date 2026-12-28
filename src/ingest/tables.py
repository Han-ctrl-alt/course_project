from __future__ import annotations

import re
from dataclasses import dataclass, field

from config.settings import MAX_TABLE_CHARS, MAX_HEADER_ROWS

_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_BACKTICK_RE = re.compile(r"`")
_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_SPACE_RE = re.compile(r"[ \t\u3000]+")
_TOC_HINT_RE = re.compile(r"第[一二三四五六七八九十]+节")
_GENERIC_COL_RE = re.compile(r"^列\d+$")


@dataclass
class TableBlock:
    """一张表的结构化表示。"""

    headers: list[str]
    rows: list[list[str]]
    caption: str = ""
    parts: list[str] = field(default_factory=list)
    is_toc: bool = False

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return len(self.headers)


def is_table_line(line: str) -> bool:
    """判断一行是否属于 Markdown 表格。"""
    stripped = line.strip()
    return stripped.startswith("|") and stripped.count("|") >= 2


def is_separator(line: str) -> bool:
    return bool(_SEP_RE.match(line.strip()))


def split_row(line: str) -> list[str]:
    """拆分表格行（支持 ``\\|`` 转义竖线）。"""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    cells: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in body:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "|":
            cells.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    cells.append("".join(buf))
    return cells


def clean_cell(text: str) -> str:
    """单元格文本清洗。"""
    text = _BR_RE.sub("", text)
    text = _TAG_RE.sub("", text)
    text = _BOLD_RE.sub(r"\1", text)
    text = _BACKTICK_RE.sub("", text)
    text = text.replace("\\|", "|").replace("\u00a0", " ")
    text = _SPACE_RE.sub(" ", text)
    return text.strip()


_MERGE_TAIL_CHARS = set("年月日期度份末初底中计期")


def _should_merge_cells(tail: str, nxt: str) -> bool:
    """判断 `<br>` 之后的那一格是否只是被切断的同一个表头。

    年报里两种 `<br>` 必须区分：
    - ``2025年<br>|末<br>`` → 同一表头被换行切断（要合并，且跨两列）；
    - ``项目<br>|期末余额|`` → 表头末尾换行，下一格是另一列（不能合并）；
    - ``拆出资金<br>|||`` → 换行后是空列（不能合并，否则列错位）。
    """
    nxt = nxt.strip()
    if not nxt or len(nxt) > 3:
        return False
    if len(nxt) == 1:
        return True
    return bool(tail) and tail[-1] in _MERGE_TAIL_CHARS


def merge_wrapped_cells(cells: list[str], allow_span: bool = True) -> list[tuple[str, int]]:
    """合并被 ``<br>`` 切断的单元格。

    表头里 ``2025年<br>|末<br>`` 实际是"2025年末"一个跨两列的表头，
    因此 ``allow_span=True`` 时合并结果为 1 个文本 + 跨 2 列；
    数据行里 ``<br>`` 只是单元格内换行，``allow_span=False`` 时只拼文本、不跨列。

    Returns:
        [(文本, 跨列数), ...]
    """
    merged: list[tuple[str, int]] = []
    idx = 0
    while idx < len(cells):
        text = cells[idx]
        tail = _BR_RE.sub("", text).strip()
        nxt_raw = cells[idx + 1] if idx + 1 < len(cells) else ""
        nxt_clean = _BR_RE.sub("", nxt_raw).strip()
        if _BR_RE.search(text) and _should_merge_cells(tail, nxt_clean):
            joined = tail + (" " if _is_ascii_edge(tail, nxt_clean) else "") + nxt_clean
            merged.append((clean_cell(joined), 2 if allow_span else 1))
            idx += 2
            continue
        merged.append((clean_cell(text), 1))
        idx += 1
    return merged


def _is_ascii_edge(left: str, right: str) -> bool:
    left = left.rstrip()
    right = right.lstrip()
    if not left or not right:
        return False
    return left[-1].isascii() and right[0].isascii()


def _is_blank(text: str) -> bool:
    return clean_cell(text) in {"", "-", "—", "/", "\\"}


def _expand_header_row(cells: list[tuple[str, int]], width: int) -> list[str]:
    """把带跨列的表头行展开为 width 列。"""
    row: list[str] = []
    for text, span in cells:
        span = max(1, span)
        for _ in range(span):
            row.append(text)
    if len(row) < width:
        # 跨列信息丢失时按末尾补空，保持列数对齐
        row.extend([""] * (width - len(row)))
    return row[:width]


def _combine_headers(header_rows: list[list[str]]) -> list[str]:
    """多级表头按列纵向合并，去重后用 '/' 连接。"""
    if not header_rows:
        return []
    width = max(len(r) for r in header_rows)
    headers: list[str] = []
    for col in range(width):
        labels: list[str] = []
        for row in header_rows:
            value = clean_cell(row[col]) if col < len(row) else ""
            if value and value not in labels:
                labels.append(value)
        headers.append(" / ".join(labels) if labels else f"列{col + 1}")
    return headers


def _looks_like_subheader(row: list[str], first_header: str) -> bool:
    """判断分隔行之后的第一行是否其实是"二级表头"。

    Markdown 只允许一行表头，但年报里"2025年末 / 金额、占总资产比例"这类
    两级表头非常普遍。二级表头行的特征：单元格都很短、没有长数字、
    首列为空或与表头首列同名。
    """
    if not row:
        return False
    first = clean_cell(row[0])
    if first and first != first_header:
        return False
    cells = [clean_cell(c) for c in row if clean_cell(c)]
    if not cells:
        return False
    if any(len(c) > 12 for c in cells):
        return False
    if any(re.search(r"\d[\d,]{3,}", c) for c in cells):
        return False
    # 至少两个非空单元格才配得上"表头"
    return len(cells) >= 2


def _looks_not_header(row: list[str]) -> bool:
    """判断某行是否其实不是表头（跨页续表的首行常是"流动负债："这类分区行）。"""
    cells = [clean_cell(c) for c in row]
    non_empty = [c for c in cells if c]
    if not non_empty:
        return True
    if any(_GENERIC_COL_RE.match(c) for c in non_empty):
        return True
    if cells and (cells[0].endswith("：") or cells[0].endswith(":")):
        return True
    # 表头几乎都是数字：说明这是数据行
    numeric = sum(1 for c in non_empty if re.fullmatch(r"[-+]?[\d,]+\.?\d*%?", c))
    return numeric >= max(1, len(non_empty) - 1)


def is_valid_header(headers: list[str]) -> bool:
    """表头是否可复用（用于跨页续表继承表头）。"""
    cleaned = [clean_cell(h) for h in headers if clean_cell(h)]
    if len(cleaned) < 2:
        return False
    return not _looks_not_header(headers) and not any(_GENERIC_COL_RE.match(h) for h in cleaned)


def parse_table(
    lines: list[str],
    caption: str = "",
    fallback_headers: list[str] | None = None,
) -> TableBlock | None:
    """把连续的表格行解析为结构化表格。

    Args:
        lines: 连续的以 ``|`` 开头的行（含分隔行）。
        caption: 表题（通常取自表格上方最近的段落）。

    Returns:
        :class:`TableBlock`；若判定不是有效表格则返回 ``None``。
    """
    header_raw: list[list[str]] = []
    data_raw: list[list[str]] = []
    seen_sep = False

    for line in lines:
        if is_separator(line):
            seen_sep = True
            continue
        cells = split_row(line)
        (data_raw if seen_sep else header_raw).append(cells)

    # 有些表格（尤其是跨页财务报表）没有 Markdown 分隔行，此时首行即表头；
    # 但跨页续表的首行往往是"流动负债："这类分区行，需要用上一页的表头兜底。
    if not seen_sep:
        if len(header_raw) < 2:
            return None
        if fallback_headers and _looks_not_header(header_raw[0]):
            data_raw = header_raw
            header_raw = []
        else:
            data_raw = header_raw[1:]
            header_raw = header_raw[:1]

    if not data_raw:
        return None
    if not header_raw and not fallback_headers:
        header_raw = [data_raw.pop(0)] if data_raw else []

    # 二级表头：把分隔行之后紧随的"短行"提升为表头
    while header_raw and data_raw and len(header_raw) < MAX_HEADER_ROWS:
        probe = [clean_cell(t) for t, _ in merge_wrapped_cells(data_raw[0], allow_span=False)]
        first_header = clean_cell(merge_wrapped_cells(header_raw[0])[0][0]) if header_raw[0] else ""
        if _looks_like_subheader(probe, first_header):
            header_raw.append(data_raw.pop(0))
        else:
            break

    data_counts = [len(r) for r in data_raw if any(not _is_blank(c) for c in r)]
    if not data_counts:
        return None
    width = max(set(data_counts), key=data_counts.count)

    # 表头：最多取前 MAX_HEADER_ROWS 行，展开跨列后纵向合并
    header_rows: list[list[str]] = []
    for idx, cells in enumerate(header_raw[:MAX_HEADER_ROWS]):
        merged = merge_wrapped_cells(cells)
        row = _expand_header_row(merged, width)
        if idx == 0:
            header_rows.append(row)
        elif any(clean_cell(c) for c in row):
            header_rows.append(row)
    headers = _combine_headers(header_rows)

    # 表头质量兜底：泛化列名/分区行/纯数字行都不算表头，能匹配就沿用上一张表的表头
    if fallback_headers and len(fallback_headers) == width and (
        not header_rows or _looks_not_header(header_raw[0]) or any(_GENERIC_COL_RE.match(h) for h in headers)
    ):
        headers = fallback_headers

    rows: list[list[str]] = []
    for cells in data_raw:
        merged = [clean_cell(t) for t, _ in merge_wrapped_cells(cells, allow_span=False)]
        if len(merged) < width:
            merged.extend([""] * (width - len(merged)))
        merged = merged[:width]
        if all(_is_blank(c) for c in merged):
            continue
        rows.append(merged)

    if not rows:
        return None

    # 目录页伪装成表格：单列且内容都是"第X节 ... 页码"
    if width == 1:
        joined = " ".join(r[0] for r in rows)
        if _TOC_HINT_RE.search(joined) or joined.count("第") >= 3:
            return None
        return None

    return TableBlock(headers=headers, rows=rows, caption=caption)


def render_markdown(headers: list[str], rows: list[list[str]]) -> str:
    """渲染为 Markdown 表格（列宽不补齐，节省 token）。"""
    def fmt(cell: str) -> str:
        return cell.replace("|", "\\|").replace("\n", " ") or ""

    lines = [
        "| " + " | ".join(fmt(h) for h in headers) + " |",
        "|" + "|".join(["---"] * len(headers)) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(fmt(c) for c in row) + " |")
    return "\n".join(lines)


def split_table(table: TableBlock, max_chars: int = MAX_TABLE_CHARS) -> list[str]:
    """按行把大表切成若干段，每段都重复表头。

    财务报表（资产负债表、现金流量表）常有 60+ 行，整表塞进一个 chunk 会
    超出块大小、稀释向量语义。切段后每段仍自带表头，单段即可独立回答
    "某科目本年金额是多少"。
    """
    full = render_markdown(table.headers, table.rows)
    if len(full) <= max_chars or len(table.rows) <= 3:
        return [full]

    header_line = "| " + " | ".join(table.headers) + " |\n|" + "|".join(["---"] * len(table.headers)) + "|"
    header_len = len(header_line)
    parts: list[list[list[str]]] = []
    current: list[list[str]] = []
    current_len = header_len
    for row in table.rows:
        row_len = len("| " + " | ".join(row) + " |") + 1
        if current and current_len + row_len > max_chars:
            parts.append(current)
            current = []
            current_len = header_len
        current.append(row)
        current_len += row_len
    if current:
        parts.append(current)

    if len(parts) <= 1:
        return [full]
    return [render_markdown(table.headers, part) for part in parts]


def table_to_text(table: TableBlock) -> str:
    """把表格转成"表头：值"的线性文本，用于向量特征（表格语义更集中）。"""
    lines: list[str] = []
    for row in table.rows[:40]:
        pairs = [f"{h}：{c}" for h, c in zip(table.headers, row) if c]
        if pairs:
            lines.append("；".join(pairs))
    return "\n".join(lines)
