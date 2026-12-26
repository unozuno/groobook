"""발주 엑셀 → (분원, 교재명, 부수) 목록.

- 추가발주(additional): 마지막 시트. 2행 머리글(A 분원명·B 교재명·C 부수), 3행부터 '계' 행 전까지.
- 최초발주(initial): 2행 머리글에 교재명 열과 그 오른쪽 분원 열들('계' 열 전까지), 3행부터 '계' 행 전까지.
  칸의 숫자가 그 분원이 시킨 부수다 (빈 칸·0 은 발주 없음).
"""
from dataclasses import dataclass

from processors.quarterly_order.books import BookFileError, cell_text, parse_count, read_grid
from processors.quarterly_order.models import norm_text

KINDS = {"additional": "추가발주", "initial": "최초발주"}
HEADER_ROW = 1   # 2행 (0 부터 셈)


@dataclass
class OrderRow:
    campus: str
    book: str
    qty: int


def _col_letter(idx: int) -> str:
    out, n = "", idx + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _header(grid: list[list]) -> list:
    if len(grid) <= HEADER_ROW:
        raise BookFileError(["발주 엑셀에 내용이 없습니다 (2행 머리글이 필요합니다)."])
    return grid[HEADER_ROW]


def _parse_additional(grid: list[list]) -> list[OrderRow]:
    header = [norm_text(cell_text(v)) for v in _header(grid)[:3]] + ["", "", ""]
    if "분원" not in header[0] or header[1] != "교재명":
        raise BookFileError(["추가발주 양식이 아닙니다. 마지막 시트의 2행이 '분원명 · 교재명 · 부수' 여야 합니다."])
    rows, errors = [], []
    for r in range(HEADER_ROW + 1, len(grid)):
        row = list(grid[r]) + [None, None, None]
        campus, book = cell_text(row[0]), cell_text(row[1])
        if norm_text(campus) in ("계", "합계"):
            break
        if not campus and not book and row[2] is None:
            continue
        line = r + 1
        if not campus:
            errors.append(f"{line}행: 분원명이 비어 있습니다.")
        if not book:
            errors.append(f"{line}행: 교재명이 비어 있습니다.")
        ok, qty = parse_count(row[2])
        if not ok or not qty:
            errors.append(f"{line}행: 부수가 1 이상의 숫자가 아닙니다.")
        if campus and book and ok and qty:
            rows.append(OrderRow(campus, book, qty))
    if errors:
        raise BookFileError(errors)
    return rows


def _parse_initial(grid: list[list]) -> list[OrderRow]:
    header = [cell_text(v) for v in _header(grid)]
    keys = [norm_text(h) for h in header]
    if "교재명" not in keys or (keys and "분원" in keys[0]):
        raise BookFileError(["최초발주 양식이 아닙니다. 2행에 '교재명' 과 그 오른쪽에 분원명이 있어야 합니다."])
    name_col = keys.index("교재명")
    campus_cols = []
    for c in range(name_col + 1, len(header)):
        if keys[c] in ("계", "합계") or not keys[c]:
            break
        campus_cols.append((c, "".join(header[c].split())))   # 셀 안 줄바꿈 제거 ('대치\n본원' → '대치본원')
    if not campus_cols:
        raise BookFileError(["최초발주 엑셀에서 분원 열을 찾을 수 없습니다."])
    rows, errors = [], []
    for r in range(HEADER_ROW + 1, len(grid)):
        row = grid[r]
        book = cell_text(row[name_col]) if name_col < len(row) else ""
        if norm_text(book) in ("계", "합계"):
            break
        if not book:
            continue
        for c, campus in campus_cols:
            ok, qty = parse_count(row[c] if c < len(row) else None)
            if not ok:
                errors.append(f"{_col_letter(c)}{r + 1} 칸({campus} · {book}): 부수가 숫자가 아닙니다.")
            elif qty:
                rows.append(OrderRow(campus, book, qty))
    if errors:
        raise BookFileError(errors)
    return rows


def parse_order_file(data: bytes, filename: str, kind: str) -> list[OrderRow]:
    if kind not in KINDS:
        raise BookFileError(["발주 유형을 선택해 주세요 (추가발주 / 최초발주)."])
    if (filename or "").lower().endswith(".csv"):
        raise BookFileError(["발주 엑셀은 .xlsx 파일만 올릴 수 있습니다."])
    grid = read_grid(data, filename, last_sheet=True)
    rows = _parse_additional(grid) if kind == "additional" else _parse_initial(grid)
    if not rows:
        raise BookFileError(["발주 엑셀에 발주 내용이 없습니다."])
    return rows
