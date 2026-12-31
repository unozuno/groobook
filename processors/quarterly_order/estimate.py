"""분기발주서의 분원별 납품서를 견적서 엑셀에 붙이고, 1번 시트 '견적서' 의 납품처별 수량·금액을 다시 집계한다.

- 파일: 바탕화면/'{연}년 {MM}월 매출청구서_내신교재'/'{연}년 {MM}월 윤이사님 SEC {n}분기 교재 청구서.xlsx' — 연·월은 접수일자, 분기는 무시. 파일을 새로 만들지 않는다.
- 견적서 표: 1번 시트에서 B열이 '납품처' 인 머리글 아래, B열이 처음 빈 행 전까지. B값을 주소록(캠퍼스명·약칭)으로 분원에 대응한다.
- 시트 이름: {약칭}{번호}. 같은 분원 시트(이름이 캠퍼스명·약칭 + 숫자, 숫자가 없으면 1)의 가장 큰 번호 + 1.
- 위치: 같은 분원의 마지막 시트 뒤. 없으면 설정의 납품처 순서에서 뒤에 오는 분원의 첫 시트 앞, 그것도 없으면 맨 끝.
- 집계: 견적서 표의 모든 납품처 행에 대해 G(수량) = 그 분원 시트들의 D{합계행} 합, K(금액) = G{합계행} 합 수식으로 다시 쓴다.
  비고(N) 등 다른 칸은 건드리지 않는다.
- 이미 반영된 납품서인지는 비교하지 않는다: 같은 날 같은 교재·수량이 다시 들어올 수 있으므로 발주마다 새 시트를 붙인다.
- 저장은 workbook_io.safe_save (백업·검증·원본 보호) 로만 한다. dry_run=True 이면 파일을 바꾸지 않는다.
"""
import re
from datetime import date
from pathlib import Path
from typing import Optional

from processors.order_form import calc_cache as cc
from processors.order_form import desktop_paths as dp
from processors.order_form import workbook_io as wio
from processors.order_form.naming import SHEET_NAME_MAX, sanitize_sheet_name
from processors.order_form.reflect import ReflectItem, ReflectResult
from processors.quarterly_order.builder import CampusNote, QuarterlyDoc, write_delivery_sheet
from processors.quarterly_order.campuses import campus_index, resolve
from processors.quarterly_order.models import norm_text

TARGET = "estimate"
HEADER_TEXT = "납품처"
HEADER_SEARCH_ROWS = 40
COL_PLACE, COL_QTY, COL_AMT = 2, 7, 11          # B 납품처 · G 수량 · K 금액
# 납품서 시트의 합계 행이 있는 열 → (수량 열, 금액 열). 합계가 B열이면 예전 B~G 양식(D·G),
# A열이면 7행 머리글의 '수량' 위치로 판별: 공통발주서식 A~F(C·F) / 분기발주서 A~G(D·G)
SHEET_COLS = {1: ("C", "F"), 2: ("D", "G")}
_NUM_SUFFIX = re.compile(r"^(.*?)(\d*)$")
_PLAIN_SHEET = re.compile(r"[^\W\d]\w*")            # 따옴표 없이 참조할 수 있는 시트명 (글자로 시작, 글자·숫자·_)
_CELL_LIKE = re.compile(r"[A-Za-z]{1,3}\d+")          # 'MPC1' 처럼 셀 주소로 읽히는 이름은 따옴표가 필요


class EstimateError(Exception):
    pass


# ───────── 파일 찾기 ─────────

def estimate_folder_name(d: date) -> str:
    return f"{d.year}년 {d.month:02d}월 매출청구서_내신교재"


def estimate_file_pattern(d: date) -> re.Pattern:
    """'{연}년 {MM}월 윤이사님 SEC {n}분기 교재 청구서.xlsx' — 분기 숫자는 무시한다 (공백을 지운 이름과 비교)."""
    return re.compile(rf"^{d.year}년{d.month:02d}월윤이사님SEC[1-4]분기교재청구서\.xlsx$")


def find_estimate_file(received: Optional[date], desktop_dir: str) -> Path:
    """접수일자의 연·월로 견적서 파일을 찾는다. 파일을 새로 만들지 않는다."""
    if received is None:
        raise EstimateError("접수일자가 비어 있어 견적서 파일(연·월)을 정할 수 없습니다.")
    info = dp.resolve_desktop(desktop_dir)
    if not info.exists:
        raise EstimateError("바탕화면 폴더를 찾을 수 없습니다. 이 기능은 파일이 있는 PC에서 서버를 실행할 때만 쓸 수 있습니다. "
                            f"경로는 설정 → 공통 → 기타에서 지정할 수 있습니다. ({info.path})")
    folder_name = estimate_folder_name(received)
    folder = dp.find_child(info.path, folder_name, want_dir=True)
    sample = f"{received.year}년 {received.month:02d}월 윤이사님 SEC 1분기 교재 청구서.xlsx"
    if folder is None:
        raise EstimateError(f"견적서 폴더를 찾을 수 없습니다: {info.path / folder_name} "
                            f"(접수일자 {received.year}년 {received.month}월 기준)")
    pattern = estimate_file_pattern(received)
    matches = sorted((f for f in folder.iterdir()
                      if f.is_file() and not f.name.startswith(("~$", ".")) and pattern.match(dp.norm_name(f.name))),
                     key=lambda f: f.name)
    if not matches:
        raise EstimateError(f"견적서 파일을 찾을 수 없습니다: {folder / sample} (분기 숫자는 달라도 됩니다. "
                            f"접수일자 {received.year}년 {received.month}월 기준)")
    if len(matches) > 1:
        raise EstimateError(f"{received.year}년 {received.month}월 견적서 파일이 {len(matches)}개라 어느 것인지 정할 수 없습니다: "
                            + ", ".join(f.name for f in matches))
    return matches[0]


# ───────── 견적서 표 · 시트 분석 ─────────

def estimate_rows(ws) -> list[tuple[int, str]]:
    """견적서 표의 (행 번호, 납품처) 목록."""
    header = None
    for r in range(1, min(ws.max_row, HEADER_SEARCH_ROWS) + 1):
        if norm_text(str(ws.cell(r, COL_PLACE).value or "")) == HEADER_TEXT:
            header = r
            break
    if header is None:
        raise EstimateError(f"1번 시트 '{ws.title}' 에서 '{HEADER_TEXT}' 머리글을 찾지 못했습니다.")
    rows = []
    for r in range(header + 1, ws.max_row + 1):
        text = str(ws.cell(r, COL_PLACE).value or "").strip()
        if not text:
            break
        rows.append((r, text))
    return rows


def total_row(ws) -> Optional[tuple[int, str, str]]:
    """납품서 시트의 합계 행 → (행, 수량 열 글자, 금액 열 글자). 합계가 A열이면 현재 양식(C·F), B열이면 예전 양식(D·G)."""
    for r in range(1, ws.max_row + 1):
        for col in (1, 2):
            if norm_text(str(ws.cell(r, col).value or "")) == "합계":
                if col == 1 and norm_text(str(ws.cell(7, 4).value or "")) == "수량":
                    return (r, "D", "G")
                return (r, *SHEET_COLS[col])
    return None


def sheet_ref(title: str) -> str:
    """수식 안의 시트 표기. 견적서 예시처럼 필요할 때만 따옴표를 붙인다 (대치본원1 / '1동탄1' / 'MPC1')."""
    if _PLAIN_SHEET.fullmatch(title) and not _CELL_LIKE.fullmatch(title):
        return title
    return "'" + title.replace("'", "''") + "'"


class _Book:
    """열린 견적서 워크북에서 분원별 시트·견적서 행을 찾는다."""

    def __init__(self, wb, settings: dict):
        self.wb = wb
        self.est = wb.worksheets[0]
        self.c_index = campus_index(settings.get("address_book", []))
        self.rows = estimate_rows(self.est)
        self.row_of: dict[str, int] = {}
        for r, text in self.rows:
            self.row_of.setdefault(self.key(text), r)
        order = []
        for text in settings.get("quarterly_campus_order", []):
            if self.key(text) not in order:
                order.append(self.key(text))
        self.rank = {name: i for i, name in enumerate(order)}

    def key(self, text: str) -> str:
        """분원 식별자: 주소록 캠퍼스명. 주소록에 없는 납품처(예: SIS)는 이름 그대로 묶는다."""
        entry = resolve(text, self.c_index)
        return entry["name"] if entry else "raw:" + norm_text(text)

    def campus_of(self, title: str) -> tuple[Optional[str], int]:
        """시트명 → (분원 식별자, 번호). '죽전' 처럼 번호가 없으면 1. 견적서 표·주소록 어디에도 없으면 (None, 0)."""
        m = _NUM_SUFFIX.match(title.strip())
        base, num = m.group(1), m.group(2)
        for text, n in ((base, int(num) if num else 1), (title, 1)):   # 이름 자체가 숫자로 끝나는 분원도 고려
            if not text:
                continue
            k = self.key(text)
            if not k.startswith("raw:") or k in self.row_of:
                return k, n
        return None, 0

    def sheets_of(self, campus: str) -> list[tuple[str, int]]:
        return [(ws.title, n) for ws in self.wb.worksheets[1:]
                for c, n in [self.campus_of(ws.title)] if c == campus]

    def insert_index(self, campus: str) -> int:
        titles = [ws.title for ws in self.wb.worksheets]
        mine = [i for i, t in enumerate(titles) if i > 0 and self.campus_of(t)[0] == campus]
        if mine:
            return mine[-1] + 1
        my_rank = self.rank.get(campus, len(self.rank))
        for i, t in enumerate(titles):
            if i == 0:
                continue
            c = self.campus_of(t)[0]
            if c is not None and self.rank.get(c, len(self.rank)) > my_rank:
                return i
        return len(titles)


def _new_title(book: _Book, note: CampusNote, taken: set[str]) -> str:
    label = note.sheet_label or note.campus
    nums = [n for _, n in book.sheets_of(note.campus)]
    n = max(nums, default=0) + 1
    while True:
        title = sanitize_sheet_name(f"{label}{n}")[:SHEET_NAME_MAX]
        if norm_text(title) not in taken:
            return title
        n += 1


def _write_totals(book: _Book) -> set[str]:
    """견적서 표의 모든 납품처 행 G·K 수식을 다시 쓴다. 바꾼 셀 좌표를 돌려준다."""
    changed: set[str] = set()
    for campus, r in book.row_of.items():
        parts = []
        for title, _ in book.sheets_of(campus):
            found = total_row(book.wb[title])
            if found is not None:
                parts.append((title, *found))
        if not parts:
            continue
        qty = "=" + "+".join(f"{sheet_ref(t)}!{q}{last}" for t, last, q, _ in parts)
        amt = "=" + "+".join(f"{sheet_ref(t)}!{a}{last}" for t, last, _, a in parts)
        for col, formula in ((COL_QTY, qty), (COL_AMT, amt)):
            cell = book.est.cell(r, col)
            if cell.value != formula:
                cell.value = formula
                changed.add(cell.coordinate)
    return changed


# ───────── 반영 ─────────

def reflect(doc: QuarterlyDoc, settings: dict, dry_run: bool = True) -> ReflectResult:
    out = ReflectResult()

    def item(note: Optional[CampusNote], status: str, message: str, file: str = "", detail: str = "", backup: str = ""):
        campus = (note.sheet_label or note.campus) if note else "-"
        out.items.append(ReflectItem(TARGET, campus, status, message, file, detail, backup))

    try:
        path = find_estimate_file(doc.received_date, settings.get("desktop_dir", ""))
    except EstimateError as e:
        item(None, "error", str(e))
        return out
    try:
        wio.check_writable(path)
        wb = wio.open_workbook(path)
    except wio.WorkbookIOError as e:
        item(None, "error", str(e), str(path))
        return out

    rank = {(n.sheet_label or n.campus): i for i, n in enumerate(doc.notes)}
    try:
        try:
            book = _Book(wb, settings)
        except EstimateError as e:
            item(None, "error", f"견적서 구조를 확인하지 못해 반영하지 않습니다. ({e})", str(path))
            return out

        taken = {norm_text(t) for t in wb.sheetnames}
        plans: list[tuple[CampusNote, str, int]] = []
        for note in doc.notes:
            label = note.sheet_label or note.campus
            row = book.row_of.get(note.campus)
            if row is None:
                item(note, "skip", f"견적서 표(납품처)에 '{label}' 이(가) 없어 건너뜁니다. "
                                   "납품처 이름이 주소록의 캠퍼스명·약칭과 같은지 확인해 주세요.", str(path))
                continue
            title = _new_title(book, note, taken)
            taken.add(norm_text(title))
            plans.append((note, title, row))
            if dry_run:
                item(note, "ok", f"'{title}' 시트를 추가하고 견적서 {row}행의 수량·금액을 다시 집계합니다.", str(path), title)

        if dry_run or not plans:
            return out

        snap = wio.snapshot(wb)
        orig_cache = wio.load_cached_numbers(path)
        for note, title, _ in plans:
            idx = book.insert_index(note.campus)
            ws = wb.create_sheet(title, idx)
            write_delivery_sheet(ws, doc, note, include_job_no=False)    # 견적서에는 작업번호 없이 붙인다
        changed = _write_totals(book)
        cached = cc.compute_cached(wb, orig_cache, snap, volatile=(book.est.title,))
        try:
            backup = wio.safe_save(wb, path, snap, allowed={book.est.title: changed},
                                   new_sheets=[t for _, t, _ in plans], cached=cached,
                                   order_after=[ws.title for ws in wb.worksheets])
        except wio.WorkbookIOError as e:
            for note, title, _ in plans:
                item(note, "error", str(e), str(path), title)
            return out
        for note, title, row in plans:
            item(note, "done", f"'{title}' 시트를 추가하고 견적서 {row}행의 수량·금액을 다시 집계했습니다.",
                 str(path), title, str(backup))
        return out
    finally:
        out.items.sort(key=lambda it: rank.get(it.campus, -1))      # 결과는 분원(납품서) 순서대로
        wb.close()
