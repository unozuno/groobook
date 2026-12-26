"""교재정보 파일(xlsx·csv) 읽기와 교재명 찾기.

파일은 분기발주서 발주서 시트의 표와 같은 열 순서다:
NO·규격·제본·내지(용지, 색도)·표지(용지, 색도)·코팅·교재명·발주수량·1도·청간지·4도·페이지합계.
'교재명' 머리글이 있는 행을 찾아 그 아래를 읽으므로, 머리글이 1행인 표와 7행인 발주서 양식을 모두 받는다.
"""
import csv
import difflib
from io import BytesIO, StringIO

from openpyxl import load_workbook
from pydantic import ValidationError

from processors.quarterly_order.models import QuarterlyBook, norm_text

HEADER_SEARCH_ROWS = 30
# 교재명 열을 기준으로 한 각 칸의 위치 (교재명 = I열)
_TEXT_OFFSETS = {"size": -7, "binding": -6, "inner_paper": -5, "inner_print": -4,
                 "cover_paper": -3, "cover_print": -2, "coating": -1}
_INT_OFFSETS = {"no": -8, "mono": 2, "insert": 3, "color": 4, "pages": 5}
_INT_LABELS = {"no": "NO", "mono": "1도", "insert": "청간지", "color": "4도", "pages": "페이지합계"}


class BookFileError(ValueError):
    """사람이 읽을 수 있는 한국어 메시지 목록."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def read_grid(data: bytes, filename: str, last_sheet: bool = False) -> list[list]:
    """파일 → 셀 값의 2차원 목록. csv 는 utf-8(BOM 포함) → cp949 순으로 읽는다."""
    if (filename or "").lower().endswith(".csv"):
        for enc in ("utf-8-sig", "cp949"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise BookFileError(["csv 파일의 글자 인코딩을 알 수 없습니다. 엑셀(.xlsx)로 저장해 올려 주세요."])
        return [list(row) for row in csv.reader(StringIO(text))]
    try:
        wb = load_workbook(BytesIO(data), data_only=True)
    except Exception as exc:
        raise BookFileError(["엑셀 파일을 열 수 없습니다. .xlsx 또는 .csv 파일인지 확인해 주세요."]) from exc
    ws = wb.worksheets[-1] if last_sheet else wb.worksheets[0]
    return [list(row) for row in ws.iter_rows(values_only=True)]


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_count(value) -> tuple[bool, int | None]:
    """빈 칸 → (True, None). 0 이상의 정수 → (True, n). 그 외 → (False, None)."""
    if value is None or isinstance(value, bool):
        return (value is None), None
    if isinstance(value, (int, float)):
        if value < 0 or float(value) != int(value):
            return False, None
        return True, int(value)
    s = str(value).strip().replace(",", "")
    if s in ("", "-"):
        return True, None
    try:
        f = float(s)
    except ValueError:
        return False, None
    if f < 0 or f != int(f):
        return False, None
    return True, int(f)


def _get(row: list, idx: int):
    return row[idx] if 0 <= idx < len(row) else None


def parse_book_file(data: bytes, filename: str) -> list[dict]:
    """교재정보 파일 → 교재 dict 목록 (QuarterlyBook 형식). 문제가 있으면 BookFileError."""
    grid = read_grid(data, filename)
    header_row = name_col = None
    for r, row in enumerate(grid[:HEADER_SEARCH_ROWS]):
        for c, v in enumerate(row):
            if norm_text(cell_text(v)) == "교재명":
                header_row, name_col = r, c
                break
        if header_row is not None:
            break
    if header_row is None:
        raise BookFileError(["'교재명' 머리글을 찾을 수 없습니다. 발주서 표와 같은 양식인지 확인해 주세요."])
    if name_col < 8:
        raise BookFileError(["교재명은 I열에 있어야 합니다 (NO·규격·제본·내지 2칸·표지 2칸·코팅 다음)."])

    books, errors, seen = [], [], {}
    for r in range(header_row + 1, len(grid)):
        row = grid[r]
        if norm_text(cell_text(_get(row, name_col - 8))) == "합계":
            break
        name = cell_text(_get(row, name_col))
        if not name:
            continue
        line = r + 1
        book = {"name": name}
        for key, off in _TEXT_OFFSETS.items():
            book[key] = cell_text(_get(row, name_col + off))
        for key, off in _INT_OFFSETS.items():
            ok, num = parse_count(_get(row, name_col + off))
            if not ok:
                errors.append(f"{line}행 '{name}': {_INT_LABELS[key]} 칸이 숫자가 아닙니다.")
            book[key] = num
        key = norm_text(name)
        if key in seen:
            errors.append(f"{line}행 '{name}': {seen[key]}행과 교재명이 같습니다.")
            continue
        seen[key] = line
        books.append(book)
    if not books and not errors:
        errors.append("교재가 한 권도 없습니다.")
    if errors:
        raise BookFileError(errors)
    try:
        return [QuarterlyBook.model_validate(b).model_dump() for b in books]
    except ValidationError as exc:
        raise BookFileError([e["msg"].removeprefix("Value error, ") for e in exc.errors()]) from exc


def book_index(books: list[dict]) -> dict[str, dict]:
    return {norm_text(b["name"]): b for b in books}


def find_book(name: str, index: dict[str, dict]) -> dict | None:
    """공백·대소문자를 무시하고 같은 이름의 교재."""
    return index.get(norm_text(name))


def suggest(name: str, books: list[dict], limit: int = 5, cutoff: float = 0.5) -> list[str]:
    """등록된 교재 중 이름이 비슷한 것 (비슷한 순서)."""
    target = norm_text(name)
    scored = []
    for b in books:
        ratio = difflib.SequenceMatcher(None, target, norm_text(b["name"])).ratio()
        if ratio >= cutoff:
            scored.append((ratio, b["name"]))
    scored.sort(key=lambda x: -x[0])
    return [n for _, n in scored[:limit]]
