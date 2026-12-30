"""분기발주서 엑셀 생성 (openpyxl) — 발주서 1장 + 분원별 납품서.

레이아웃은 `newtaskasset/분기발주서sample.xlsx` 를 따르되
- 발주서는 표(A~O열)만 만든다 (샘플 P열의 '=J*N'·'/8000' 칸 없음, 덩이수 O열은 공란).
- 납품서의 페이지·단가는 외부 가격표 VLOOKUP 대신 값으로, 주소·담당자도 공통설정 주소록 값으로 쓴다.
- 샘플의 노란 강조 칸은 넣지 않는다.
"""
from dataclasses import dataclass, field
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side

from processors.order_form.naming import sanitize_sheet_name, unique_sheet_name
from processors.order_form.xlsx_builder import (
    CENTER, DATE_FMT, GREEN, LEFT, RIGHT, _page_setup, _set, delivery_row_count, workbook_bytes,
)
from processors.quarterly_order.models import slot_label

PACKAGING_TEXT = "댐지포장(답지 OPP포장 / 중철교재 박스포장)"
DATE_WD_FMT = '[$-412]yyyy"년" m"월" d"일" aaaa'    # 2027년 12월 31일 금요일 (로캘을 한국어로 고정해 요일 이름이 항상 한글)
ACC_FMT = '_-* #,##0_-;\\-* #,##0_-;_-* "-"_-;_-@_-'
QTY_FMT = '#,##0_);[Red]\\(#,##0\\)'
BLANK0_FMT = '#,###'           # 0 은 공란으로 보인다

_THIN, _MED, _DBL = Side(style="thin"), Side(style="medium"), Side(style="double")
MED_BOX = Border(left=_MED, right=_MED, top=_MED, bottom=_MED)
THIN_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
BOTTOM_MED = Border(bottom=_MED)
VCENTER = Alignment(vertical="center")
NAME_ALIGN = Alignment(horizontal="left", vertical="center", wrap_text=True)

F10, F10B = Font(size=10), Font(size=10, bold=True)
F11, F11B = Font(size=11), Font(size=11, bold=True)
F12B, F16B, F22B = Font(size=12, bold=True), Font(size=16, bold=True), Font(size=22, bold=True)

ORDER_HEADER_ROW = 7
ORDER_FIRST_ROW = 8
DELIV_HEADER_ROW = 9
DELIV_FIRST_ROW = 10
ORDER_WIDTHS = {"A": 5.33, "B": 10.83, "C": 10.83, "D": 19.41, "E": 10.83, "F": 12.0, "G": 10.83, "H": 10.83,
                "I": 47.0, "J": 12.5, "K": 12.5, "L": 12.5, "M": 12.5, "N": 12.5, "O": 8.66}
DELIV_WIDTHS = {"A": 0.16, "B": 7.83, "C": 44.16, "D": 11.66, "E": 11.66, "F": 11.66, "G": 17.5}
# 발주서 표의 글자 열: (열 번호, 교재 dict 키)
_TEXT_COLS = ((2, "size"), (3, "binding"), (4, "inner_paper"), (5, "inner_print"),
              (6, "cover_paper"), (7, "cover_print"), (8, "coating"))


@dataclass
class OrderLine:
    """발주서 한 줄 — 교재 사양 + 분원 합산 발주수량."""
    book: dict
    qty: int


@dataclass
class NoteLine:
    name: str
    qty: int
    pages: int | None
    price: int | None


@dataclass
class CampusNote:
    """분원 한 곳의 납품서."""
    campus: str                 # 주소록 정식 캠퍼스명
    address: str = ""
    contact: str = ""
    sheet_label: str = ""       # 시트명과 수령자 칸에 쓰는 약칭 (없으면 campus)
    lines: list[NoteLine] = field(default_factory=list)


@dataclass
class QuarterlyDoc:
    year: int
    quarter: int
    received_date: date
    due_date: date
    campus_text: str
    lines: list[OrderLine]
    notes: list[CampusNote]


def order_total_row(n_lines: int) -> int:
    return ORDER_FIRST_ROW + max(1, n_lines)


def delivery_total_row(n_lines: int) -> int:
    return DELIV_FIRST_ROW + delivery_row_count(n_lines)


# ───────── 발주서 ─────────

def write_order_sheet(ws, doc: QuarterlyDoc) -> None:
    for col, w in ORDER_WIDTHS.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:O1")
    _set(ws, 1, 1, f"그루북 최선 {slot_label(doc.year, doc.quarter)} 교재 제작 요청서", font=F16B)

    info = (("접수일자", doc.received_date, DATE_WD_FMT, LEFT), ("납기일자", doc.due_date, DATE_WD_FMT, LEFT),
            ("납품학원", doc.campus_text, None, LEFT), ("포장", PACKAGING_TEXT, None, LEFT))
    for i, (label, value, fmt, align) in enumerate(info, start=1):
        r = i + 1
        _set(ws, r, 1, i, font=F12B)
        _set(ws, r, 2, label, font=F12B)
        _set(ws, r, 3, value or None, font=F12B, align=align, fmt=fmt)

    h = ORDER_HEADER_ROW
    ws.merge_cells(start_row=h, start_column=4, end_row=h, end_column=5)
    ws.merge_cells(start_row=h, start_column=6, end_row=h, end_column=7)
    headers = {1: "NO", 2: "규격", 3: "제본", 4: "내지", 6: "표지", 8: "코팅", 9: "교재명", 10: "발주수량",
               11: "1도", 12: "청간지", 13: "4도", 14: "페이지합계", 15: "덩이수"}
    for col in range(1, 16):
        _set(ws, h, col, headers.get(col), font=F12B if 10 <= col <= 13 else F11B, fill=GREEN, border=MED_BOX)

    n = max(1, len(doc.lines))
    first, last = ORDER_FIRST_ROW, ORDER_FIRST_ROW + n - 1
    for idx in range(n):
        r = first + idx
        line = doc.lines[idx] if idx < len(doc.lines) else None
        b = line.book if line else {}
        _set(ws, r, 1, b.get("no"), font=F11B, border=MED_BOX)   # 교재정보에 등록된 NO
        for col, key in _TEXT_COLS:
            _set(ws, r, col, b.get(key) or None, font=F11B, border=MED_BOX)
        _set(ws, r, 9, b.get("name") or None, font=F10B, border=MED_BOX)
        _set(ws, r, 10, line.qty if line else None, font=F12B, align=VCENTER, border=MED_BOX, fmt=ACC_FMT)
        for col, key in ((11, "mono"), (12, "insert"), (13, "color")):
            _set(ws, r, col, b.get(key), font=F12B, align=VCENTER, border=MED_BOX, fmt=ACC_FMT)
        parts = [b.get(k) for k in ("mono", "insert", "color") if b.get(k) is not None]
        pages = b.get("pages")
        if line and parts and sum(parts) == pages:
            pages = f"=K{r}+L{r}+M{r}"
        _set(ws, r, 14, pages, font=F11B, border=MED_BOX, fmt=ACC_FMT)
        _set(ws, r, 15, None, font=F11B, border=MED_BOX, fmt=ACC_FMT)

    t = last + 1
    ws.merge_cells(start_row=t, start_column=1, end_row=t, end_column=9)
    for col in range(1, 10):
        _set(ws, t, col, "합계" if col == 1 else None, font=F11B, border=MED_BOX)
    for col in range(10, 15):
        letter = "JKLMN"[col - 10]
        _set(ws, t, col, f"=SUM({letter}{first}:{letter}{last})", font=F11B, border=MED_BOX, fmt=ACC_FMT)
    _set(ws, t, 15, None, font=F11B, border=MED_BOX, fmt=ACC_FMT)

    for r in range(1, t + 1):
        ws.row_dimensions[r].height = 30
    _page_setup(ws)


# ───────── 납품서 ─────────

def _row_border(col: int, top=None, bottom=_THIN) -> Border:
    """납품서 표(B~G열)의 한 칸 — 바깥 좌우는 굵게, 안쪽은 가늘게."""
    return Border(left=_MED if col == 2 else _THIN, right=_MED if col == 7 else _THIN, top=top, bottom=bottom)


def write_delivery_sheet(ws, doc: QuarterlyDoc, note: CampusNote) -> None:
    for col, w in DELIV_WIDTHS.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:G1")
    _set(ws, 1, 1, "납   품   명   세   서", font=F22B)

    _set(ws, 3, 2, "납품일: ", font=F12B, align=VCENTER, border=BOTTOM_MED)
    _set(ws, 3, 3, doc.due_date, font=F12B, border=BOTTOM_MED, fmt=DATE_FMT)

    _set(ws, 5, 2, "수령자", font=F12B, align=VCENTER, border=THIN_BOX)
    _set(ws, 5, 3, note.sheet_label or note.campus, font=F12B, border=THIN_BOX)
    _set(ws, 5, 6, "공급자", font=F12B, border=THIN_BOX)
    _set(ws, 5, 7, "그루북", font=F12B, border=THIN_BOX)

    _set(ws, 7, 2, "아래와 같이 납품합니다.", font=F12B, align=VCENTER)

    for col, text in zip(range(2, 8), ("no", "제품명", "수량", "페이지", "단가", "금액")):
        _set(ws, DELIV_HEADER_ROW, col, text, font=F11B, border=_row_border(col, top=_MED, bottom=_DBL))

    n = delivery_row_count(len(note.lines))
    first, last = DELIV_FIRST_ROW, DELIV_FIRST_ROW + n - 1
    for idx in range(n):
        r = first + idx
        line = note.lines[idx] if idx < len(note.lines) else None
        top = _DBL if idx == 0 else None
        _set(ws, r, 2, idx + 1, font=F11, border=_row_border(2, top))
        _set(ws, r, 3, line.name if line else None, font=F10, align=NAME_ALIGN, border=_row_border(3, top))
        _set(ws, r, 4, line.qty if line else None, font=F11, align=RIGHT, border=_row_border(4, top), fmt=QTY_FMT)
        _set(ws, r, 5, line.pages if line else None, font=F11, align=RIGHT, border=_row_border(5, top), fmt=BLANK0_FMT)
        _set(ws, r, 6, line.price if line else None, font=F11, align=RIGHT, border=_row_border(6, top), fmt=BLANK0_FMT)
        _set(ws, r, 7, f"=D{r}*F{r}", font=F11, align=RIGHT, border=_row_border(7, top), fmt=BLANK0_FMT)

    t = last + 1
    _set(ws, t, 2, "합계", font=F11, border=_row_border(2, bottom=_MED))
    _set(ws, t, 3, None, font=F11, border=_row_border(3, bottom=_MED))
    _set(ws, t, 4, f"=SUM(D{first}:D{last})", font=F11, align=RIGHT, border=_row_border(4, bottom=_MED), fmt=ACC_FMT)
    _set(ws, t, 5, None, font=F11, border=_row_border(5, bottom=_MED))
    _set(ws, t, 6, None, font=F11, border=_row_border(6, bottom=_MED))
    _set(ws, t, 7, f"=SUM(G{first}:G{last})", font=F11, align=RIGHT, border=_row_border(7, bottom=_MED), fmt=ACC_FMT)

    addr_row = t + 2
    _set(ws, addr_row, 2, f"인수처 주소 : {note.address}".rstrip(), font=F12B, align=LEFT)
    _set(ws, addr_row + 1, 2, f"인수 담당자 : {note.contact}".rstrip(), font=F12B, align=LEFT)
    _set(ws, addr_row + 1, 6, "서명", font=F12B, align=LEFT, border=BOTTOM_MED)
    _set(ws, addr_row + 1, 7, "(인)", font=F12B, align=RIGHT, border=BOTTOM_MED)

    for r in range(1, addr_row + 2):
        ws.row_dimensions[r].height = 25
    ws.row_dimensions[t + 1].height = 9.5
    _page_setup(ws)


# ───────── 워크북 ─────────

def delivery_sheet_names(notes: list[CampusNote]) -> list[str]:
    taken = {"발주서"}
    names = []
    for note in notes:
        name = unique_sheet_name(sanitize_sheet_name(f"납품서_{note.sheet_label or note.campus}"), taken)
        taken.add(name)
        names.append(name)
    return names


def build_workbook(doc: QuarterlyDoc) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "발주서"
    write_order_sheet(ws, doc)
    for note, name in zip(doc.notes, delivery_sheet_names(doc.notes)):
        write_delivery_sheet(wb.create_sheet(name), doc, note)
    return workbook_bytes(wb)
