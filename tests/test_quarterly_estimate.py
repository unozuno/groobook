"""분기발주서 → 견적서 파일 반영 (processors/quarterly_order/estimate.py)."""
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from main import app
from processors.order_form import settings_store
from processors.order_form import workbook_io as wio
from processors.order_form.seed import build_seed_settings
from processors.order_form.settings_models import validate_settings
from processors.quarterly_order import estimate, service
from processors.quarterly_order.books import parse_book_file
from tests.test_quarterly_order import BOOK_CSV

REL = "2026년 12월 매출청구서_내신교재/2026년 12월 윤이사님 SEC 1분기 교재 청구서.xlsx"
PLACES = ["대치본원", "송파캠퍼스", "일산캠퍼스", "SIS"]
SAMPLE = Path(__file__).resolve().parent.parent / "newtaskasset" / "초기견적서.xlsx"


def _note_sheet(wb, title, lines, total_row):
    """기존 납품서 시트: C3 납품일, 10행부터 품목, B{total_row} '합계'."""
    ws = wb.create_sheet(title)
    ws["C3"] = "기존"
    for i, (name, qty, amount) in enumerate(lines):
        ws.cell(10 + i, 3, name)
        ws.cell(10 + i, 4, qty)
        ws.cell(10 + i, 7, amount)
    ws.cell(total_row, 2, "합계")
    ws.cell(total_row, 4, f"=SUM(D10:D{total_row - 1})")
    ws.cell(total_row, 7, f"=SUM(G10:G{total_row - 1})")


def build_estimate_file(path: Path, places=PLACES):
    wb = Workbook()
    ws = wb.active
    ws.title = "견적서"
    ws["B1"] = "견  적  서"
    for col, text in (("B", "납품처"), ("D", "품목"), ("G", "수량"), ("K", "금액"), ("N", "비고")):
        ws[f"{col}12"] = text
    for i, name in enumerate(places):
        ws.cell(13 + i, 2, name)
        ws.cell(13 + i, 4, "2027년 SEC 1분기 교재")
        ws.cell(13 + i, 14, "12/1")
    ws["J10"] = f"=SUM(G13:H{12 + len(places) + 1})"
    _note_sheet(wb, "대치본원1", [("지난 교재", 7, 7000)], 20)
    _note_sheet(wb, "송파", [("지난 교재", 3, 3000)], 20)       # 번호 없는 시트 = 1번
    _note_sheet(wb, "SIS", [("지난 교재", 1, 1000)], 15)        # 주소록에 없는 납품처
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


@pytest.fixture
def desk(tmp_path):
    d = tmp_path / "Desktop"
    build_estimate_file(d / REL)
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
            "targets": {"estimate": True, "summary": False}}
    data.update(kw)
    return service.reflect(service.ReflectIn.model_validate(data), settings)


def statuses(result):
    return [(i["campus"], i["status"]) for i in result["items"]]


def test_sheets_inserted_by_campus_order_and_totals_rewritten(qsettings, desk):
    res = run(qsettings)
    assert statuses(res) == [("송파", "done"), ("일산", "done")]
    assert res["items"][0]["detail"] == "송파2" and res["items"][0]["backup"]
    wb = load_workbook(desk / REL)
    # 송파2 는 '송파' 바로 뒤, 시트가 없던 일산은 순서상 뒤에 오는 SIS 앞
    assert wb.sheetnames == ["견적서", "대치본원1", "송파", "송파2", "일산1", "SIS"]
    est = wb["견적서"]
    assert est["G13"].value == "=대치본원1!D20" and est["K13"].value == "=대치본원1!G20"
    assert est["G14"].value == "=송파!D20+송파2!C14" and est["K14"].value == "=송파!G20+송파2!F14"   # 예전(B~G) 시트는 D·G, 새(A~F) 시트는 C·F
    assert est["G15"].value == "=일산1!C14" and est["G16"].value == "=SIS!D15"
    assert est["N14"].value == "12/1"                                  # 비고는 그대로
    assert wb["송파2"]["B5"].value == "송파" and wb["송파2"]["A14"].value == "합계"
    cached = load_workbook(desk / REL, data_only=True)["견적서"]
    assert cached["G14"].value == 3 + 18 and cached["G15"].value == 20 and cached["J10"].value == 7 + 21 + 20 + 1
    assert cached["K14"].value == 3000 + wb["송파2"]["E9"].value * 10 + wb["송파2"]["E10"].value * 8


def test_dry_run_changes_nothing(qsettings, desk):
    before = (desk / REL).read_bytes()
    res = run(qsettings, dry_run=True)
    assert statuses(res) == [("송파", "ok"), ("일산", "ok")]
    assert "'송파2' 시트를 추가" in res["items"][0]["message"] and "'일산1'" in res["items"][1]["message"]
    assert (desk / REL).read_bytes() == before


def test_same_note_again_is_appended_as_next_number(qsettings, desk):
    """같은 날 같은 교재·수량이 다시 들어올 수 있으므로 중복으로 보지 않고 매번 새 시트를 붙인다."""
    run(qsettings)
    res = run(qsettings)
    assert statuses(res) == [("송파", "done"), ("일산", "done")]
    assert [i["detail"] for i in res["items"]] == ["송파3", "일산2"]
    res = run(qsettings, rows=[("송파", "Voca Smart", 4)])
    assert res["items"][0]["detail"] == "송파4"
    wb = load_workbook(desk / REL)
    assert wb.sheetnames == ["견적서", "대치본원1", "송파", "송파2", "송파3", "송파4", "일산1", "일산2", "SIS"]
    assert wb["견적서"]["G14"].value == "=송파!D20+송파2!C14+송파3!C14+송파4!C14"


def test_campus_missing_from_estimate_table_is_skipped(qsettings, desk):
    build_estimate_file(desk / REL, places=["대치본원", "송파캠퍼스"])
    res = run(qsettings)
    assert statuses(res) == [("송파", "done"), ("일산", "skip")]
    assert "견적서 표(납품처)에 '일산'" in res["items"][1]["message"]
    assert "일산1" not in load_workbook(desk / REL).sheetnames


def test_without_campus_order_new_campus_goes_to_end(qsettings, desk):
    qsettings["quarterly_campus_order"] = []
    run(qsettings)
    assert load_workbook(desk / REL).sheetnames[-1] == "일산1"


def test_file_found_by_received_month_ignoring_quarter_and_spaces(qsettings, desk):
    folder = (desk / REL).parent
    (desk / REL).rename(folder / "2026년 12월   윤이사님 SEC 3분기 교재 청구서.xlsx")      # 분기·공백이 달라도 된다
    assert statuses(run(qsettings, dry_run=True))[0][1] == "ok"


@pytest.mark.parametrize("received, needle", [("2027-01-05", "견적서 폴더를 찾을 수 없습니다"), ("", "접수일자")])
def test_wrong_month_or_missing_received_date_is_error(qsettings, received, needle):
    if received == "":
        with pytest.raises(service.QuarterlyOrderError):      # 접수일자 없음은 generate 와 같은 입력 오류
            run(qsettings, received_date=received, dry_run=True)
        return
    res = run(qsettings, received_date=received, dry_run=True)
    assert statuses(res) == [("-", "error")] and needle in res["items"][0]["message"]


def test_folder_ok_but_file_missing_or_ambiguous(qsettings, desk):
    folder = (desk / REL).parent
    (folder / "2026년 12월 김철수 SEC 1분기 교재 청구서.xlsx").write_bytes(b"x")                 # 윤이사님이 아님
    (folder / "2026년 12월 분당캠퍼스 청구서_내신교재.xlsx").write_bytes(b"x")                    # 분원별 청구서
    assert statuses(run(qsettings, dry_run=True))[0][1] == "ok"                                  # 위 둘은 후보가 아니다
    shutil.copyfile(desk / REL, folder / "2026년 12월 윤이사님 SEC 2분기 교재 청구서.xlsx")
    res = run(qsettings, dry_run=True)
    assert statuses(res) == [("-", "error")] and "2개" in res["items"][0]["message"]
    (folder / "2026년 12월 윤이사님 SEC 2분기 교재 청구서.xlsx").unlink()
    (desk / REL).unlink()
    res = run(qsettings, dry_run=True)
    assert "견적서 파일을 찾을 수 없습니다" in res["items"][0]["message"] and "분기 숫자는 달라도" in res["items"][0]["message"]


def test_locked_or_unrecognized_file_is_error(qsettings, desk):
    lock = (desk / REL).parent / ("~$" + Path(REL).name)
    lock.write_bytes(b"x")
    res = run(qsettings)
    assert statuses(res) == [("-", "error")] and "열려 있는" in res["items"][0]["message"]
    lock.unlink()
    wb = load_workbook(desk / REL)
    wb["견적서"]["B12"] = "기타"
    wb.save(desk / REL)
    res = run(qsettings)
    assert statuses(res) == [("-", "error")] and "'납품처' 머리글" in res["items"][0]["message"]


def test_input_errors_block_like_generate(qsettings):
    with pytest.raises(service.QuarterlyOrderError):
        run(qsettings, rows=[("없는분원", "Voca Smart", 1)])


@pytest.mark.parametrize("title, ref", [("대치본원1", "대치본원1"), ("1동탄1", "'1동탄1'"), ("MPC1", "'MPC1'"),
                                        ("SIS", "SIS"), ("송파 2", "'송파 2'"), ("a'b", "'a''b'")])
def test_sheet_ref_quotes_only_when_needed(title, ref):
    assert estimate.sheet_ref(title) == ref


def test_api_reflect(qsettings, desk):
    settings_store.save_settings(qsettings)
    client = TestClient(app)
    body = {"slot_id": "s271", "received_date": "2026-12-18", "due_date": "2026-12-22", "campus_text": "송파",
            "rows": [{"campus": "송파", "book": "Voca Smart", "qty": 2}], "book_map": {}, "prices": {}, "targets": {"estimate": True, "summary": False}}
    res = client.post("/api/quarterly-order/reflect", json={**body, "dry_run": True})
    assert res.status_code == 200 and res.json()["items"][0]["status"] == "ok"
    res = client.post("/api/quarterly-order/reflect", json={**body, "dry_run": False})
    assert res.json()["items"][0]["status"] == "done" and "송파2" in load_workbook(desk / REL).sheetnames
    res = client.post("/api/quarterly-order/reflect", json={**body, "rows": [{"campus": "x", "book": "y", "qty": 1}]})
    assert res.status_code == 422 and res.json()["errors"]


def test_v5_and_v6_settings_migrate_to_v7():
    s = build_seed_settings()
    s["schema_version"] = 5
    del s["quarterly_campus_order"]
    s["quarterly_slots"] = [{"id": "q", "year": 2027, "quarter": 1, "books": []}]
    settings_store._write_atomic(settings_store.settings_path(), s)
    loaded = settings_store.load_settings()
    assert loaded["schema_version"] == 7 and loaded["quarterly_campus_order"][:2] == ["대치본원", "대치S관"]
    loaded["quarterly_campus_order"] = []
    assert settings_store.save_settings(loaded)["quarterly_campus_order"] == []
    # v6 파일에 남아 있던 견적서 경로는 버려진다
    s = build_seed_settings()
    s["schema_version"] = 6
    s["quarterly_slots"] = [{"id": "q", "year": 2027, "quarter": 1, "books": [], "estimate_path": "옛/경로.xlsx"}]
    settings_store._write_atomic(settings_store.settings_path(), s)
    assert "estimate_path" not in settings_store.load_settings()["quarterly_slots"][0]


@pytest.mark.skipif(not SAMPLE.exists(), reason="newtaskasset/초기견적서.xlsx 없음")
def test_real_sample_estimate_keeps_links_and_matches_result_layout(qsettings, desk):
    shutil.copyfile(SAMPLE, desk / REL)
    res = run(qsettings, rows=[("중계", "Voca Smart", 5), ("1동탄", "Voca Smart", 3)])
    assert statuses(res) == [("중계", "done"), ("1동탄", "done")]
    assert wio.check_package_integrity(desk / REL) == []
    wb = load_workbook(desk / REL)
    names = wb.sheetnames
    assert names.index("중계3") == names.index("중계2") + 1 and names.index("1동탄2") == names.index("1동탄1") + 1
    est = wb["견적서"]
    assert est["G16"].value == "=중계1!D54+중계2!D20+중계3!C14"
    assert est["G22"].value == "='1동탄1'!D54+'1동탄2'!C14"
    assert est["G13"].value == "=대치본원1!D54" and est["G20"].value == "=죽전!D54+죽전2!D20"
    assert len(wb._external_links) == len(load_workbook(SAMPLE)._external_links)


def test_attached_delivery_sheet_has_no_job_no_and_uses_common_layout(qsettings, desk):
    """견적서에 붙는 납품서는 작업번호 없이(E3:F3 빈칸), 공통발주서 납품서와 같은 A~F 양식으로 붙는다."""
    run(qsettings, job_no="0123")
    ws = load_workbook(desk / REL)["송파2"]
    assert ws["E2"].value is None and "E2:F2" in {str(m) for m in ws.merged_cells.ranges}
    assert ws["A9"].value == 1 and ws["B9"].value and ws["A14"].value == "합계"
    assert ws["C14"].value == "=SUM(C9:C13)" and ws["F14"].value == "=SUM(F9:F13)"
