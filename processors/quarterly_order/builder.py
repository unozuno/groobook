"""분기발주서 엑셀 생성 (openpyxl) — 발주서 1장 + 분원별 납품서.

레이아웃은 `newtaskasset/분기발주서sample.xlsx` 를 따르되
- 발주서는 표(A~O열)만 만든다 (샘플 P열의 '=J*N'·'/8000' 칸 없음, 덩이수 O열은 공란).
- 납품서는 공통발주서 납품서(`xlsx_builder.write_delivery_sheet`)와 같은 양식(A~F열)이고, 페이지·단가는 값으로,
  주소·담당자는 공통설정 주소록 값으로 쓴다.
- 샘플의 노란 강조 칸은 넣지 않는다.
"""
from dataclasses import dataclass, field
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from processors.order_form.naming import sanitize_sheet_name, unique_sheet_name
from processors.order_form.xlsx_builder import (
    BOTTOM, BOX, CENTER, DATE_FMT, DCOL_AMOUNT, DCOL_NAME, DCOL_NO, DCOL_PAGES, DCOL_PRICE, DCOL_QTY,
    DELIV_FIRST_ITEM_ROW, F20, F24, GREEN, LEFT, NUM_FMT, RIGHT, ROW_H, SIDES, TEXT_FMT,
    _DOUBLE, _job_no_value, _outline_medium, _page_setup, _set, delivery_row_count, workbook_bytes,
)

PACKAGING_TEXT = "댐지포장(답지 OPP포장 / 중철교재 박스포장)"
ACC_FMT = '_-* #,##0_-;\\-* #,##0_-;_-* "-"_-;_-@_-'

_THIN, _MED, _DBL = Side(style="thin"), Side(style="medium"), Side(style="double")
MED_BOX = Border(left=_MED, right=_MED, top=_MED, bottom=_MED)
VCENTER = Alignment(vertical="center")

F10, F10B = Font(size=10), Font(size=10, bold=True)
F11, F11B = Font(size=11), Font(size=11, bold=True)
F12B = Font(size=12, bold=True)

ORDER_HEADER_ROW = 7
ORDER_FIRST_ROW = 8
TITLE_FILL = PatternFill("solid", fgColor="FFFF00")     # 제목의 'N분기' 칸 배경 (노란색)
ORDER_WIDTHS = {"A": 5.33, "B": 10.83, "C": 10.83, "D": 19.41, "E": 10.83, "F": 12.0, "G": 10.83, "H": 10.83,
                "I": 47.0, "J": 12.5, "K": 12.5, "L": 12.5, "M": 12.5, "N": 12.5, "O": 8.66}
# 납품서: 제품명은 B:C 병합(36+43.3 ≈ 560px), 납품일·수령자 라벨은 A:B(기존 폭)에 둔다
DELIV_WIDTHS = {"A": 5.8, "B": 36, "C": 43.3, "D": 17.1, "E": 17.1, "F": 17.1, "G": 17.1, "H": 9}
QC_NO, QC_NAME, QC_QTY, QC_PAGES, QC_PRICE, QC_AMOUNT = 1, 2, 4, 5, 6, 7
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
    qty: int | None             # None = 주문 없음 (수량·공급액 칸을 비운다)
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
    job_no: str = ""            # 작업번호 (문자열 — 앞자리 0 보존)


def order_total_row(n_lines: int) -> int:
    return ORDER_FIRST_ROW + max(1, n_lines)


def delivery_total_row(n_lines: int) -> int:
    return DELIV_FIRST_ITEM_ROW + delivery_row_count(n_lines)


# ───────── 발주서 ─────────

def write_order_sheet(ws, doc: QuarterlyDoc) -> None:
    for col, w in ORDER_WIDTHS.items():
        ws.column_dimensions[col].width = w

    # 1행 제목: A~O 를 3칸으로 나눠 가운데(I) 칸만 'N분기' 노란 배경 — A1:H1 그루북 최선(우측) · I1 N분기 · J1:O1 교재 제작 요청서(좌측)
    ws.merge_cells("A1:H1")
    _set(ws, 1, 1, "그루북 최선", font=F20, align=RIGHT)
    _set(ws, 1, 9, f"{doc.quarter}분기", font=F20, fill=TITLE_FILL)
    ws.merge_cells("J1:O1")
    _set(ws, 1, 10, "교재 제작 요청서", font=F20, align=LEFT)

    # 작업번호 (문자열, 앞자리 0 보존)
    ws.merge_cells("N2:O2")
    _set(ws, 2, 14, _job_no_value(doc.job_no), font=F20, fmt=TEXT_FMT)

    info = (("접수일자", doc.received_date, DATE_FMT, CENTER), ("납기일자", doc.due_date, DATE_FMT, CENTER),
            ("납품학원", doc.campus_text, None, LEFT), ("포장", PACKAGING_TEXT, None, LEFT))
    for i, (label, value, fmt, align) in enumerate(info, start=1):
        r = i + 1
        _set(ws, r, 1, i, font=F12B)
        _set(ws, r, 2, label, font=F12B)
        if fmt:                       # 긴 날짜(요일까지)는 칸을 넘치면 ### 로 보이므로 C:E 를 병합해 넓힌다
            ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=5)
        else:                         # 납품학원·포장: 접수일자·납기일자처럼 칸 안에서 가운데 정렬
            align = CENTER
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

def write_delivery_sheet(ws, doc: QuarterlyDoc, note: CampusNote, include_job_no: bool = True) -> None:
    """공통발주서 납품서와 같은 모양이되 제품명 열을 B:C 병합(≈560px)으로 넓힌 A~G 양식.
    include_job_no=False 는 견적서 파일에 붙일 때."""
    for col, w in DELIV_WIDTHS.items():
        ws.column_dimensions[col].width = w
    last_col = QC_AMOUNT

    ws.merge_cells("A1:G1")
    _set(ws, 1, 1, "납   품   명   세   서", font=F24)

    # 작업번호는 2행 (테두리 없음)
    ws.merge_cells("F2:G2")
    _set(ws, 2, 6, _job_no_value(doc.job_no) if include_job_no else None, font=F20, fmt=TEXT_FMT)

    ws.merge_cells("A3:B3")
    _set(ws, 3, 1, "납품일", font=F12B, border=BOTTOM)
    _set(ws, 3, 2, None, border=BOTTOM)
    ws.merge_cells("C3:D3")
    _set(ws, 3, 3, doc.due_date, font=F12B, border=BOTTOM, fmt=DATE_FMT)
    for c in (5, 6, 7):
        _set(ws, 3, c, None, border=BOTTOM)

    ws.merge_cells("A5:B5")
    _set(ws, 5, 1, "수령자", font=F12B, border=BOX)
    _set(ws, 5, 2, None, border=BOX)
    _set(ws, 5, 3, note.sheet_label or note.campus, font=F12B, border=BOX)
    _set(ws, 5, 4, None, border=SIDES)
    _set(ws, 5, 5, None, border=SIDES)
    _set(ws, 5, 6, "공급자", font=F12B, border=BOX)
    _set(ws, 5, 7, "그루북", font=F12B, border=BOX)

    _set(ws, 6, 1, "아래와 같이 납품합니다.", font=F12B, align=LEFT)

    for rng in ("A7:A8", "B7:C8", "D7:D8", "E7:G7"):
        ws.merge_cells(rng)
    for r in (7, 8):
        for c in range(1, last_col + 1):
            _set(ws, r, c, None, font=F12B, border=BOX)
    for ref, text in (("A7", "no"), ("B7", "제품명"), ("D7", "수량"), ("E7", "인쇄단가   (Vat 별도)"),
                      ("E8", "페이지"), ("F8", "단가"), ("G8", "공급액")):
        ws[ref].value = text

    n = delivery_row_count(len(note.lines))
    first = DELIV_FIRST_ITEM_ROW
    last = first + n - 1
    for idx in range(n):
        r = first + idx
        line = note.lines[idx] if idx < len(note.lines) else None
        ordered = bool(line and line.qty)
        ws.merge_cells(start_row=r, start_column=QC_NAME, end_row=r, end_column=QC_NAME + 1)
        _set(ws, r, QC_NO, idx + 1, font=F12B, border=BOX)
        _set(ws, r, QC_NAME, line.name if line else None, font=F12B, align=LEFT, border=BOX)
        _set(ws, r, QC_NAME + 1, None, font=F12B, border=BOX)
        _set(ws, r, QC_QTY, line.qty if ordered else None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)
        _set(ws, r, QC_PAGES, line.pages if line else None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)
        _set(ws, r, QC_PRICE, line.price if line else None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)
        _set(ws, r, QC_AMOUNT, f"=D{r}*F{r}" if ordered else None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)

    t = last + 1
    ws.merge_cells(start_row=t, start_column=QC_NAME, end_row=t, end_column=QC_NAME + 1)
    _set(ws, t, QC_NO, "합계", font=F12B, border=BOX)
    _set(ws, t, QC_NAME, None, font=F12B, border=BOX)
    _set(ws, t, QC_NAME + 1, None, font=F12B, border=BOX)
    _set(ws, t, QC_QTY, f"=SUM(D{first}:D{last})", font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)
    _set(ws, t, QC_PAGES, None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)     # 페이지·단가는 합산하지 않는다
    _set(ws, t, QC_PRICE, None, font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)
    _set(ws, t, QC_AMOUNT, f"=SUM(G{first}:G{last})", font=F12B, align=RIGHT, border=BOX, fmt=NUM_FMT)

    _outline_medium(ws, 7, QC_NO, t, last_col)
    # 머리글(8행)과 첫 품목(9행) 사이는 이중선 (no·제품명·수량은 7~8행 병합이라 7행에도 지정)
    for c in range(QC_NO, last_col + 1):
        c8, c9 = ws.cell(row=8, column=c), ws.cell(row=9, column=c)
        for cell in ((ws.cell(row=7, column=c), c8) if c <= QC_QTY else (c8,)):
            bd = cell.border
            cell.border = Border(left=bd.left, right=bd.right, top=bd.top, bottom=_DOUBLE)
        bd = c9.border
        c9.border = Border(left=bd.left, right=bd.right, top=_DOUBLE, bottom=bd.bottom)

    addr_row = t + 2
    _set(ws, addr_row, 1, f"인수처 주소 : {note.address or ''}".rstrip(), font=F12B, align=LEFT)
    _set(ws, addr_row + 1, 1, f"인수 담당자 : {note.contact or ''}".rstrip(), font=F12B, align=LEFT)
    _set(ws, addr_row + 1, 6, "서명", font=F12B, align=LEFT, border=BOTTOM)
    _set(ws, addr_row + 1, 7, "      (인)", font=F12B, align=RIGHT, border=BOTTOM)

    for r in range(1, addr_row + 2):
        ws.row_dimensions[r].height = ROW_H
    ws.row_dimensions[2].height = 33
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
