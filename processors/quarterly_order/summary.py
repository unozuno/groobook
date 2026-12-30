"""분기발주서 내용을 발주집계(N월).xlsx 의 '기타집계' 시트에 한 줄씩 입력한다.

- 파일: 바탕화면/발주집계({납기일자의 월}월).xlsx (0 채움 '01월' 도 허용). 파일을 새로 만들지 않는다.
- 줄: 분원 납품서의 품목 한 줄마다 한 줄 (수량은 합산이 아니라 그 분원의 부수).
  A 일자=납기일자 · B 분원=납품서 시트 약칭 · C 학년 비움 · D 구분='교재' · E 규격 · F 제본 · G 용지(내지)
  H 표지no · K 본문No = 교재정보의 NO · I 학교 비움 · J 교재명 · L 수량 · M 1도 · N 2도(청간지) · O 4도 · P 합계 · Q 단가 비움
- 위치: 6행부터 A~Q열이 모두 빈 첫 구간(필요한 줄 수만큼 연속). 공통발주서와 같은 규칙.
- 같은 줄이 이미 있어도 비교하지 않고 항상 추가한다 (같은 날 같은 교재·수량이 다시 들어올 수 있음).
- 저장은 workbook_io.safe_save. dry_run=True 이면 파일을 바꾸지 않는다.
"""
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from processors.order_form import calc_cache as cc
from processors.order_form import desktop_paths as dp
from processors.order_form import workbook_io as wio
from processors.order_form.reflect import (SUMMARY_DATA_FIRST_ROW, SUMMARY_SHEET, ReflectItem, ReflectResult,
                                           _summary_row_empty, _write_summary_rows)
from processors.quarterly_order.builder import CampusNote, QuarterlyDoc
from processors.quarterly_order.models import norm_text

TARGET = "summary"
CATEGORY = "교재"


def rows_for(doc: QuarterlyDoc, note: CampusNote) -> list[list]:
    """한 분원의 기타집계 줄 (열 A~Q 의 값 목록)."""
    books = {norm_text(l.book.get("name", "")): l.book for l in doc.lines}
    when = datetime(doc.due_date.year, doc.due_date.month, doc.due_date.day)
    label = note.sheet_label or note.campus
    rows = []
    for line in note.lines:
        b = books.get(norm_text(line.name), {})
        rows.append([when, label, None, CATEGORY, b.get("size") or None, b.get("binding") or None, b.get("inner_paper") or None,
                     b.get("no"), None, line.name, b.get("no"), line.qty,
                     b.get("mono"), b.get("insert"), b.get("color"), b.get("pages"), None])
    return rows


def find_free_start(ws, need: int) -> int:
    r = SUMMARY_DATA_FIRST_ROW
    while not all(_summary_row_empty(ws, r + k) for k in range(need)):
        r += 1
    return r


def _span(start: int, n: int) -> str:
    return f"{start}~{start + n - 1}행" if n > 1 else f"{start}행"


def reflect(doc: QuarterlyDoc, settings: dict, dry_run: bool = True) -> ReflectResult:
    out = ReflectResult()

    def item(note: Optional[CampusNote], status: str, message: str, file: str = "", detail: str = "", backup: str = ""):
        campus = (note.sheet_label or note.campus) if note else "-"
        out.items.append(ReflectItem(TARGET, campus, status, message, file, detail, backup))

    per_note = [(n, rows_for(doc, n)) for n in doc.notes]
    per_note = [(n, r) for n, r in per_note if r]
    if not per_note:
        item(None, "skip", "입력할 품목이 없어 건너뜁니다.")
        return out
    info = dp.resolve_desktop(settings.get("desktop_dir", ""))
    if not info.exists:
        item(None, "error", "바탕화면 폴더를 찾을 수 없습니다. 이 기능은 파일이 있는 PC에서 서버를 실행할 때만 쓸 수 있습니다. "
                            f"경로는 설정 → 공통 → 기타에서 지정할 수 있습니다. ({info.path})")
        return out
    found = dp.find_summary_file(info.path, doc.due_date)
    if found.path is None:
        item(None, "error", f"발주집계 파일을 찾을 수 없습니다: {found.expected} (납기일자 {doc.due_date.month}월 기준)")
        return out
    path: Path = found.path
    try:
        wio.check_writable(path)
        wb = wio.open_workbook(path)
    except wio.WorkbookIOError as e:
        item(None, "error", str(e), str(path))
        return out
    try:
        if SUMMARY_SHEET not in wb.sheetnames:
            item(None, "error", f"'{SUMMARY_SHEET}' 시트를 찾지 못했습니다.", str(path))
            return out
        ws = wb[SUMMARY_SHEET]
        all_rows = [v for _, rows in per_note for v in rows]
        start = find_free_start(ws, len(all_rows))
        spans, at = [], start
        for note, rows in per_note:
            spans.append((note, len(rows), _span(at, len(rows))))
            at += len(rows)
        if dry_run:
            for note, n, span in spans:
                item(note, "ok", f"'{SUMMARY_SHEET}' {span}에 {n}건을 입력합니다.", str(path), span)
            return out

        snap = wio.snapshot(wb)
        orig_cache = wio.load_cached_numbers(path)
        written = _write_summary_rows(ws, all_rows, start)
        try:
            cached = cc.compute_cached(wb, orig_cache, snap, volatile=(SUMMARY_SHEET,))
            backup = wio.safe_save(wb, path, snap, allowed={SUMMARY_SHEET: written}, cached=cached)
        except wio.WorkbookIOError as e:
            for note, _, span in spans:
                item(note, "error", str(e), str(path), span)
            return out
        for note, n, span in spans:
            item(note, "done", f"'{SUMMARY_SHEET}' {span}에 {n}건을 입력했습니다.", str(path), span, str(backup))
        return out
    finally:
        wb.close()
