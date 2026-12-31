"""분기발주서 → 발주집계(N월).xlsx '기타집계' 반영 (processors/quarterly_order/summary.py)."""
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from main import app
from processors.order_form import settings_store
from processors.order_form import workbook_io as wio
from processors.order_form.seed import build_seed_settings
from processors.order_form.settings_models import validate_settings
from processors.quarterly_order import service
from processors.quarterly_order.books import parse_book_file
from tests.test_quarterly_order import BOOK_CSV

SAMPLE = Path(__file__).resolve().parent.parent / "newtaskasset" / "발주집계(12월).xlsx"


def build_summary_file(path: Path, used_rows=(), month_fmt='m"월" d"일"'):
    wb = Workbook()
    ws = wb.active
    ws.title = "고등집계"
    ws["A1"] = "고 등"
    ws = wb.create_sheet("기타집계")
    ws["A1"] = "중등 및 기타"
    for c, t in enumerate(["일자", "분원", "학년", "구분", "규격", "제본", "용지", "표지no", "학교", "교재명", "본문No", "수량"], start=1):
        ws.cell(3, c, t)
    ws["L5"], ws["P5"] = "=SUM(L6:L601)", "=SUM(P6:P601)"
    for r in used_rows:                                   # 이미 입력된 줄
        ws.cell(r, 1, datetime(2026, 12, 1))
        ws.cell(r, 2, "송파")
        ws.cell(r, 10, "지난 교재")
        ws.cell(r, 12, 10)
        ws.cell(r, 16, 100)
    for r in range(6, 40):
        ws.cell(r, 1).number_format = month_fmt
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


@pytest.fixture
def desk(tmp_path):
    d = tmp_path / "Desktop"
    build_summary_file(d / "발주집계(12월).xlsx")
    return d


@pytest.fixture
def qsettings(desk):
    s = build_seed_settings()
    s["desktop_dir"] = str(desk)
    s["quarterly_slots"] = [{"id": "s271", "year": 2027, "quarter": 1,
                             "books": parse_book_file(BOOK_CSV.encode("utf-8-sig"), "교재정보.csv")}]
    return validate_settings(s)


ROWS = [("송파", "E4 Heracules Winter Coach", 10), ("일산", "Voca Smart", 20), ("송파", "Essay Workbook 4E", 8)]


def run(settings, rows=ROWS, dry_run=False, **kw):
    data = {"slot_id": "s271", "received_date": "2026-12-18", "due_date": "2026-12-22", "campus_text": "송파, 일산",
            "rows": [{"campus": c, "book": b, "qty": q} for c, b, q in rows], "dry_run": dry_run,
            "targets": {"estimate": False, "summary": True}}
    data.update(kw)
    return service.reflect(service.ReflectIn.model_validate(data), settings)


def statuses(res):
    return [(i["campus"], i["status"]) for i in res["items"]]


def test_rows_written_per_book_from_order_sheet(qsettings, desk):
    res = run(qsettings)
    assert statuses(res) == [("송파 외 1", "done")]                      # 발주서의 맨 앞 분원 + 외 N
    assert res["items"][0]["detail"] == "6~8행" and res["items"][0]["backup"]
    ws = load_workbook(desk / "발주집계(12월).xlsx")["기타집계"]
    row = lambda r: [ws.cell(r, c).value for c in range(1, 18)]
    due = datetime(2026, 12, 22)
    # 교재 NO 순서, 수량은 분원 합산 (E4 10 · Essay 8 · Voca 20)
    assert row(6) == [due, "송파 외 1", None, "1분기", "210*297", "무선제본", "80g 미색모조", 1, None, "E4 Heracules Winter Coach", 1, 10, 96, None, None, 96, None]
    assert row(7) == [due, "송파 외 1", None, "1분기", "210*297", "무선제본", "100g 백색모조", 2, None, "Essay Workbook 4E", 2, 8, None, None, 76, 76, None]
    assert row(8) == [due, "송파 외 1", None, "1분기", "148*202", "무선제본", "80g 미색모조", 3, None, "Voca Smart", 3, 20, None, None, 464, 464, None]
    assert "월" in ws["A6"].number_format
    cached = load_workbook(desk / "발주집계(12월).xlsx", data_only=True)["기타집계"]
    assert cached["L5"].value == 38 and cached["P5"].value == 96 + 76 + 464


@pytest.mark.parametrize("text,label", [("송파", "송파"), ("송파, 일산", "송파 외 1"), (" 대치본원 ,송파캠퍼스, 중계캠퍼스 ", "대치본원 외 2"), ("", "")])
def test_campus_label(text, label):
    from processors.quarterly_order.summary import campus_label
    assert campus_label(text) == label


def test_dry_run_changes_nothing(qsettings, desk):
    before = (desk / "발주집계(12월).xlsx").read_bytes()
    res = run(qsettings, dry_run=True)
    assert statuses(res) == [("송파 외 1", "ok")] and "6~8행에 3건" in res["items"][0]["message"]
    assert (desk / "발주집계(12월).xlsx").read_bytes() == before


def test_month_file_follows_received_date_not_due_date(qsettings, desk):
    build_summary_file(desk / "발주집계(01월).xlsx")                        # 0 채움 이름도 찾는다
    res = run(qsettings, received_date="2027-01-04", due_date="2026-12-30")
    assert statuses(res) == [("송파 외 1", "done")] and "발주집계(01월)" in res["items"][0]["file"]
    assert load_workbook(desk / "발주집계(01월).xlsx")["기타집계"]["B6"].value == "송파 외 1"
    assert load_workbook(desk / "발주집계(12월).xlsx")["기타집계"]["B6"].value is None


def test_uses_first_free_block_and_always_appends_duplicates(qsettings, desk):
    build_summary_file(desk / "발주집계(12월).xlsx", used_rows=(6, 7, 9))     # 8행 한 칸만 비어 있다
    res = run(qsettings, rows=[("일산", "Voca Smart", 20)])
    assert res["items"][0]["detail"] == "8행"
    res = run(qsettings)                                                       # 3줄 필요 → 8행 한 칸으로는 모자라 10행부터
    assert [i["detail"] for i in res["items"]] == ["10~12행"]
    res = run(qsettings)                                                       # 같은 발주를 다시 넣어도 건너뛰지 않는다
    assert [i["status"] for i in res["items"]] == ["done"] and res["items"][0]["detail"] == "13~15행"
    ws = load_workbook(desk / "발주집계(12월).xlsx")["기타집계"]
    assert ws["J9"].value == "지난 교재" and ws["J8"].value == "Voca Smart"


def test_problems_are_errors(qsettings, desk):
    (desk / "발주집계(12월).xlsx").rename(desk / "발주집계(11월).xlsx")
    res = run(qsettings, dry_run=True)
    assert statuses(res) == [("송파 외 1", "error")] and "발주집계 파일을 찾을 수 없습니다" in res["items"][0]["message"]
    (desk / "발주집계(11월).xlsx").rename(desk / "발주집계(12월).xlsx")
    lock = desk / "~$발주집계(12월).xlsx"
    lock.write_bytes(b"x")
    assert "열려 있는" in run(qsettings, dry_run=True)["items"][0]["message"]
    lock.unlink()
    wb = load_workbook(desk / "발주집계(12월).xlsx")
    wb["기타집계"].title = "다른시트"
    wb.save(desk / "발주집계(12월).xlsx")
    assert "'기타집계' 시트를 찾지 못했습니다" in run(qsettings, dry_run=True)["items"][0]["message"]


def test_both_targets_are_independent(qsettings, desk):
    res = run(qsettings, targets={"estimate": True, "summary": True}, dry_run=True)   # 견적서 폴더가 없어도 발주집계는 진행
    kinds = [(i["target"], i["status"]) for i in res["items"]]
    assert kinds[0] == ("estimate", "error") and ("summary", "ok") in kinds
    assert run(qsettings, targets={"estimate": False, "summary": False}) == {"items": []}


def test_api_reflect_summary(qsettings, desk):
    settings_store.save_settings(qsettings)
    client = TestClient(app)
    body = {"slot_id": "s271", "received_date": "2026-12-18", "due_date": "2026-12-22", "campus_text": "송파",
            "rows": [{"campus": "송파", "book": "Voca Smart", "qty": 2}], "book_map": {}, "prices": {},
            "targets": {"estimate": False, "summary": True}}
    res = client.post("/api/quarterly-order/reflect", json={**body, "dry_run": False})
    item = res.json()["items"][0]
    assert item["target"] == "summary" and item["status"] == "done"
    assert load_workbook(desk / "발주집계(12월).xlsx")["기타집계"]["L6"].value == 2


@pytest.mark.skipif(not SAMPLE.exists(), reason="newtaskasset/발주집계(12월).xlsx 없음")
def test_real_sample_summary_file_appends_after_last_row(qsettings, desk):
    import shutil
    shutil.copyfile(SAMPLE, desk / "발주집계(12월).xlsx")
    res = run(qsettings)
    assert statuses(res) == [("송파 외 1", "done")]
    assert wio.check_package_integrity(desk / "발주집계(12월).xlsx") == []
    ws = load_workbook(desk / "발주집계(12월).xlsx")["기타집계"]
    start = int(res["items"][0]["detail"].split("~")[0])
    assert start > 214 and ws.cell(start, 4).value == "1분기" and ws.cell(start, 2).value == "송파 외 1"
    assert ws.cell(start - 1, 10).value == "Essay Workbook 6A"                 # 기존 마지막 줄은 그대로
