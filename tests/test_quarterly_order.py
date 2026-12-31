"""분기발주서: 교재정보·발주 엑셀 파싱, 단가, 약칭 매칭, 엑셀 생성, API."""
import copy
from datetime import datetime
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from main import app
from processors.order_form import settings_store
from processors.order_form.xlsx_builder import DATE_FMT
from processors.order_form.seed import build_seed_settings
from processors.order_form.settings_models import SettingsValidationError, validate_settings
from processors.quarterly_order import service
from processors.quarterly_order.books import BookFileError, book_index, find_book, parse_book_file, suggest
from processors.quarterly_order.campuses import campus_index, resolve
from processors.quarterly_order.parse_orders import parse_order_file
from processors.quarterly_order.pricing import quote

BOOK_CSV = """NO,규격,제본,내지,,표지,,코팅,교재명,발주수량, 1도 , 청간지 , 4도 , 페이지합계
1,210*297,무선제본,80g 미색모조,양면 2도,250g 아트지,단면 4도,무광코팅,E4 Heracules Winter Coach,, 96 ,,, 96
2,210*297,무선제본,100g 백색모조,양면 8도,250g 아트지,양면 8도,무광코팅,Essay Workbook 4E,,,, 76 , 76
3,148*202,무선제본,80g 미색모조,양면 8도,250g 아트지,단면 4도,무광코팅,Voca Smart,,,, 464 , 464
4,210*297,재단,80g 미색모조,단면 1도,,,,M3 수능 Workbook 답지,, 110 ,,, 110
5,297*420,무선제본,120g 스노우,양면 4도,,,,표에 없는 규격,,,, 40 , 40
"""


def _xlsx(build) -> bytes:
    wb = Workbook()
    build(wb)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def additional_xlsx(rows, extra_sheets=1) -> bytes:
    def build(wb):
        for i in range(extra_sheets):     # 앞쪽 시트는 지난 발주 — 읽지 않아야 한다
            old = wb.active if i == 0 else wb.create_sheet(f"old{i}")
            old.append([]); old.append(["분원명", "교       재       명", "부수"]); old.append(["송파", "지난 교재", 999])
        ws = wb.create_sheet("이번")
        ws.append([])
        ws.append(["분원명", "교       재       명", "부수"])
        for r in rows:
            ws.append(list(r))
        ws.append(["계", None, f"=SUM(C3:C{2 + len(rows)})"])
    return _xlsx(build)


def initial_xlsx(campuses, table) -> bytes:
    def build(wb):
        ws = wb.active
        ws.append(["2027년 1분기 그루북 인쇄교재 분원별 소요량"])
        ws.append([None, "교        재        명", *campuses, "계", "비                고"])
        for name, qtys in table:
            ws.append(["=ROW()-2", name, *qtys, None, "25부식 묶음"])
        ws.append([None, "계"])
    return _xlsx(build)


@pytest.fixture
def books():
    return parse_book_file(BOOK_CSV.encode("utf-8-sig"), "교재정보.csv")


@pytest.fixture
def settings(books):
    s = build_seed_settings()
    s["quarterly_slots"] = [{"id": "s271", "year": 2027, "quarter": 1, "books": books}]
    return validate_settings(s)


@pytest.fixture
def client(settings):
    settings_store.save_settings(settings)
    return TestClient(app)


# ───────── 교재정보 파일 ─────────

def test_parse_book_csv(books):
    assert [b["name"] for b in books][:2] == ["E4 Heracules Winter Coach", "Essay Workbook 4E"]
    b = books[0]
    assert (b["size"], b["binding"], b["inner_paper"], b["inner_print"]) == ("210*297", "무선제본", "80g 미색모조", "양면 2도")
    assert (b["mono"], b["insert"], b["color"], b["pages"]) == (96, None, None, 96)
    assert books[3]["cover_paper"] == "" and books[3]["coating"] == ""


def test_parse_book_xlsx_in_order_sheet_layout(books):
    """머리글이 7행에 있는 발주서 양식도 받는다 (합계 행에서 끝)."""
    def build(wb):
        ws = wb.active
        ws["A1"] = "그루북 최선 2027년 1분기 교재 제작 요청서"
        ws.cell(7, 1, "NO"); ws.cell(7, 9, "교재명")
        ws.append([1, "210*297", "무선제본", "80g 미색모조", "양면 2도", "250g 아트지", "단면 4도", "무광코팅", "A 교재", None, 96, None, None, 96])
        ws.append(["합계"])
        ws.append([9, "", "", "", "", "", "", "", "합계 아래는 무시"])
    out = parse_book_file(_xlsx(build), "양식.xlsx")
    assert [b["name"] for b in out] == ["A 교재"] and out[0]["pages"] == 96


@pytest.mark.parametrize("csv_text, needle", [
    ("a,b,c\n1,2,3\n", "교재명"),
    (BOOK_CSV + "6,210*297,,,,,,,voca  smart,,,,,10\n", "교재명이 같습니다"),
    (BOOK_CSV.replace(" 464 , 464", " 많음 , 464"), "4도"),
])
def test_parse_book_file_errors(csv_text, needle):
    with pytest.raises(BookFileError) as e:
        parse_book_file(csv_text.encode("utf-8"), "x.csv")
    assert any(needle in m for m in e.value.errors)


def test_find_book_ignores_spaces_and_case_and_suggests(books):
    index = book_index(books)
    assert find_book("  voca   SMART ", index)["name"] == "Voca Smart"
    assert find_book("Voca Smarts", index) is None
    assert suggest("Essay Workbok 4E", books)[0] == "Essay Workbook 4E"
    assert suggest("전혀 다른 이름", books) == []


# ───────── 단가 ─────────

@pytest.mark.parametrize("pages, expected", [
    (99, 99 * 37 + 1000), (100, 100 * 48), (199, 199 * 48), (200, 200 * 42), (399, 399 * 42), (400, 400 * 37),
    (1001, None), (0, None),
])
def test_quote_page_tiers_for_two_color(settings, pages, expected):
    book = {"size": "210×297", "inner_paper": "80g 미색모조", "inner_print": "양면2도", "pages": pages}
    assert quote(book, settings["quarterly_price_rules"]) == expected


def test_quote_other_tables(settings, books):
    rules = settings["quarterly_price_rules"]
    by = {b["name"]: b for b in books}
    assert quote(by["Essay Workbook 4E"], rules) == 76 * 58 + 1000        # 100g 양면 8도 1~99쪽
    assert quote(by["Voca Smart"], rules) == 464 * 36 + 1200              # 148 규격
    assert quote(by["M3 수능 Workbook 답지"], rules) == 110 * 53            # 단면 1도
    assert quote(by["표에 없는 규격"], rules) is None
    assert quote({"size": "210 x 278", "inner_paper": "100g 뉴플러스(백색)", "inner_print": "양면 8도", "pages": 120}, rules) == 120 * 58


def test_quote_first_match_wins(settings):
    rules = [{"id": "x", "sizes": [], "papers": [], "prints": [], "page_min": None, "page_max": None, "rate": 1, "base": 7},
             *settings["quarterly_price_rules"]]
    assert quote({"size": "210*297", "inner_paper": "80g 미색모조", "inner_print": "양면 2도", "pages": 96}, rules) == 103


# ───────── 주소록 약칭 ─────────

def test_campus_resolved_by_name_or_alias(settings):
    index = campus_index(settings["address_book"])
    assert resolve("송파", index)["name"] == "송파캠퍼스"
    assert resolve("하남", index)["name"] == resolve("강동 하남", index)["name"] == "강동하남캠퍼스"
    assert resolve("대치\n본원", index)["name"] == "대치본원"
    assert resolve("없는분원", index) is None


def test_alias_validation():
    s = build_seed_settings()
    s["address_book"][0]["aliases"] = [" 대치 ", "", "대치", "대치본원"]
    assert validate_settings(s)["address_book"][0]["aliases"] == ["대치"]
    s["address_book"][1]["aliases"] = ["송파"]           # 송파캠퍼스의 약칭과 겹침
    with pytest.raises(SettingsValidationError) as e:
        validate_settings(s)
    assert "약칭" in str(e.value)


def test_v4_settings_get_aliases_and_quarterly_rules():
    s = build_seed_settings()
    s["schema_version"] = 4
    for a in s["address_book"]:
        del a["aliases"]
    del s["quarterly_slots"], s["quarterly_price_rules"]
    settings_store._write_atomic(settings_store.settings_path(), s)
    loaded = settings_store.load_settings()
    assert loaded["schema_version"] == 7
    by = {a["name"]: a["aliases"] for a in loaded["address_book"]}
    assert by["송파캠퍼스"] == ["송파"] and by["강동하남캠퍼스"] == ["하남", "강동하남"] and by["대치본원"] == []
    assert len(loaded["quarterly_price_rules"]) == 10 and loaded["quarterly_slots"] == []
    loaded["quarterly_price_rules"] = []                 # 관리자가 비운 표는 다시 채우지 않는다
    assert settings_store.save_settings(loaded)["quarterly_price_rules"] == []


def test_slot_validation(settings):
    s = copy.deepcopy(settings)
    s["quarterly_slots"].append({"id": "other", "year": 2027, "quarter": 1, "books": []})
    with pytest.raises(SettingsValidationError) as e:
        validate_settings(s)
    assert "2027년 1분기" in str(e.value)


# ───────── 발주 엑셀 ─────────

def test_parse_additional_reads_last_sheet_until_total():
    data = additional_xlsx([("송파", "Voca Smart", 10), ("일산", "Voca Smart", 5), ("송파", "Essay Workbook 4E", 3)], extra_sheets=2)
    rows = parse_order_file(data, "추가.xlsx", "additional")
    assert [(r.campus, r.book, r.qty) for r in rows] == [("송파", "Voca Smart", 10), ("일산", "Voca Smart", 5), ("송파", "Essay Workbook 4E", 3)]


def test_parse_initial_matrix():
    data = initial_xlsx(["대치\n본원", "송파", "일산"], [("Voca Smart", [None, 200, 140]), ("Essay Workbook 4E", [40, 0, 10])])
    rows = parse_order_file(data, "최초.xlsx", "initial")
    assert [(r.campus, r.book, r.qty) for r in rows] == [
        ("송파", "Voca Smart", 200), ("일산", "Voca Smart", 140), ("대치본원", "Essay Workbook 4E", 40), ("일산", "Essay Workbook 4E", 10)]


@pytest.mark.parametrize("kind, maker, needle", [
    ("initial", lambda: additional_xlsx([("송파", "Voca Smart", 1)]), "최초발주 양식"),
    ("additional", lambda: initial_xlsx(["송파"], [("Voca Smart", [1])]), "추가발주 양식"),
    ("additional", lambda: additional_xlsx([("송파", "Voca Smart", "열 부")]), "부수"),
    ("additional", lambda: additional_xlsx([]), "발주 내용이 없습니다"),
    ("", lambda: additional_xlsx([("송파", "Voca Smart", 1)]), "발주 유형"),
])
def test_parse_order_file_errors(kind, maker, needle):
    with pytest.raises(BookFileError) as e:
        parse_order_file(maker(), "x.xlsx", kind)
    assert any(needle in m for m in e.value.errors)


# ───────── scan / generate ─────────

ROWS = [("송파", "E4 Heracules Winter Coach", 10), ("일산", "e4 heracules  winter coach", 5),
        ("일산", "Voca Smart", 20), ("송파", "Essay Workbook 4E", 8)]


def _req(rows=ROWS, **kw) -> service.GenerateIn:
    data = {"slot_id": "s271", "received_date": "2026-12-18", "due_date": "2026-12-22", "campus_text": "송파, 일산",
            "rows": [{"campus": c, "book": b, "qty": q} for c, b, q in rows]}
    data.update(kw)
    return service.GenerateIn.model_validate(data)


def test_scan_reports_matches_candidates_and_prices(settings):
    data = additional_xlsx([*ROWS, ("없는분원", "Essay Workbok 4E", 2)])
    out = service.scan(data, "추가.xlsx", "additional", "s271", settings)
    assert {c["raw"]: c["name"] for c in out["campuses"]} == {"송파": "송파캠퍼스", "일산": "일산캠퍼스", "없는분원": None}
    by = {b["raw"]: b for b in out["books"]}
    assert by["e4 heracules  winter coach"]["matched"] == "E4 Heracules Winter Coach"
    assert by["Essay Workbok 4E"]["matched"] is None and by["Essay Workbok 4E"]["candidates"][0] == "Essay Workbook 4E"
    prices = {b["name"]: b["auto_price"] for b in out["slot_books"]}
    assert prices["E4 Heracules Winter Coach"] == 96 * 37 + 1000 and prices["표에 없는 규격"] is None
    assert len(out["rows"]) == 5


def test_scan_needs_slot(settings):
    with pytest.raises(service.QuarterlyOrderError):
        service.scan(additional_xlsx(ROWS), "x.xlsx", "additional", "없는슬롯", settings)


def test_generate_workbook_contents(settings):
    xlsx, filename = service.generate(_req(job_no="0123"), settings)
    assert filename == "261218 그루북 최선 1분기 교재발주.xlsx"      # 접수일자(2026-12-18) 기준
    wb = load_workbook(BytesIO(xlsx))
    assert wb.sheetnames == ["발주서", "납품서_송파", "납품서_일산"]

    ws = wb["발주서"]
    merged = {str(m) for m in ws.merged_cells.ranges}
    # 제목: 연도 없이 A~O 세 칸 — A1:G1 그루북 최선 | H1 1분기(노란 배경) | I1:O1 교재 제작 요청서, 모두 20pt
    assert {"A1:G1", "I1:O1"} <= merged
    assert (ws["A1"].value, ws["H1"].value, ws["I1"].value) == ("그루북 최선", "1분기", "교재 제작 요청서")
    assert ws["H1"].fill.fgColor.rgb.endswith("FFFF00") and ws["A1"].fill.fill_type is None
    assert all(ws[c].font.sz == 20 for c in ("A1", "H1", "I1"))
    assert ws["N2"].value == "0123" and ws["N2"].font.sz == 20 and ws["N2"].number_format == "@" and "N2:O2" in merged
    assert ws["C2"].value == datetime(2026, 12, 18) and ws["C3"].value == datetime(2026, 12, 22)
    # 날짜는 공통발주서와 같은 '자세한 날짜' 서식(요일 포함)이고, 길어서 ### 가 되지 않도록 C:E 를 병합한다
    assert ws["C2"].number_format == DATE_FMT and ws["C3"].number_format == DATE_FMT
    assert {"C2:E2", "C3:E3"} <= merged
    assert ws["C4"].value == "송파, 일산" and ws["C5"].value == "댐지포장(답지 OPP포장 / 중철교재 박스포장)"
    assert {"C4:E4", "C5:E5"} <= merged and ws["C4"].alignment.horizontal == "center" and ws["C5"].alignment.horizontal == "center"
    assert [ws.cell(7, c).value for c in (1, 2, 3, 4, 6, 8, 9, 10, 11, 12, 13, 14, 15)] == [
        "NO", "규격", "제본", "내지", "표지", "코팅", "교재명", "발주수량", "1도", "청간지", "4도", "페이지합계", "덩이수"]
    # 교재정보 NO 오름차순(발주 엑셀 순서와 무관), 분원 합산, 등록된 교재명. A열은 NO
    assert [(ws.cell(r, 1).value, ws.cell(r, 9).value, ws.cell(r, 10).value) for r in (8, 9, 10)] == [
        (1, "E4 Heracules Winter Coach", 15), (2, "Essay Workbook 4E", 8), (3, "Voca Smart", 20)]
    assert [ws.cell(8, c).value for c in range(1, 9)] == [1, "210*297", "무선제본", "80g 미색모조", "양면 2도", "250g 아트지", "단면 4도", "무광코팅"]
    assert (ws["K8"].value, ws["N8"].value, ws["O8"].value) == (96, "=K8+L8+M8", None)
    assert ws["A11"].value == "합계" and ws["J11"].value == "=SUM(J8:J10)" and ws["N11"].value == "=SUM(N8:N10)"
    assert ws.max_column == 15                      # P열(=J*N, /8000) 없음

    note = wb["납품서_일산"]
    # 납품서: 공통발주서 납품서 A~F 양식, 제품명(B)만 530px. 납품일·수령자 라벨은 A열, 값은 B열(병합 없음)
    assert (note["A3"].value, note["A5"].value) == ("납품일", "수령자")
    assert note["B3"].value == datetime(2026, 12, 22) and note["B3"].number_format == DATE_FMT and note["B5"].value == "일산"
    assert note["A3"].border.bottom.style and note["B3"].border.bottom.style          # 3·4행 사이 줄은 A~B열만
    assert all(getattr(note.cell(3, c).border.bottom, "style", None) is None for c in range(3, 7))
    assert getattr(note["C5"].border.right, "style", None) is None and getattr(note["D5"].border.left, "style", None) is None   # 5행 C·D 사이 줄 없음
    assert not {"A3:B3", "B3:C3", "A5:B5"} & {str(m) for m in note.merged_cells.ranges}
    # 작업번호는 2행(E2:F2), 테두리 없음 (3행 밑줄과 분리)
    assert note["E2"].value == "0123" and note["E2"].font.sz == 20 and note["E2"].number_format == "@"
    assert note["E2"].alignment.horizontal == "center" and note["E2"].alignment.vertical == "center"
    assert note["E2"].border.bottom.style is None and note["F2"].border.bottom.style is None and note["E3"].value is None
    assert {"A1:F1", "E2:F2", "A7:A8", "B7:B8", "C7:C8", "D7:F7"} <= {str(m) for m in note.merged_cells.ranges}
    assert [note.cell(7, c).value for c in (1, 2, 3, 4)] == ["no", "제품명", "수량", "인쇄단가   (Vat 별도)"]
    assert [note.cell(8, c).value for c in (4, 5, 6)] == ["페이지", "단가", "공급액"]
    assert [note.cell(9, c).value for c in range(1, 7)] == [1, "E4 Heracules Winter Coach", 5, 96, 96 * 37 + 1000, "=C9*E9"]
    assert [note.cell(10, c).value for c in range(2, 6)] == ["Voca Smart", 20, 464, 464 * 36 + 1200]
    assert note["B9"].font.sz == 10 and note["B9"].alignment.horizontal == "left"                      # 교재명 좌정렬
    assert note["B11"].value is None and note["A14"].value == "합계"      # 5줄 틀
    assert note["C14"].value == "=SUM(C9:C13)" and note["F14"].value == "=SUM(F9:F13)"
    assert note["A16"].value.startswith("인수처 주소 : ") and note["A17"].value.startswith("인수 담당자 : ")
    assert note["E17"].value == "서명"
    assert {c: note.column_dimensions[c].width for c in "ABCDEF"} == {"A": 8.5, "B": 75, "C": 17.1, "D": 17.1, "E": 17.1, "F": 17.1}   # B = 530px
    assert note["A1"].font.sz == 24 and note.row_dimensions[2].height == 33 and note.row_dimensions[9].height == 30

    cached = load_workbook(BytesIO(xlsx), data_only=True)
    assert cached["발주서"]["J11"].value == 43 and cached["납품서_일산"]["F9"].value == 5 * (96 * 37 + 1000)


def test_generate_uses_typed_price_and_book_map(settings):
    rows = [("송파", "Essay Workbok 4E", 3), ("송파", "표에 없는 규격", 2)]
    req = _req(rows, book_map={"Essay Workbok 4E": "Essay Workbook 4E"}, prices={"Essay Workbook 4E": "5,000", "표에 없는 규격": 1234})
    wb = load_workbook(BytesIO(service.generate(req, settings)[0]))
    note = wb["납품서_송파"]
    assert [(note.cell(r, 2).value, note.cell(r, 5).value) for r in (9, 10)] == [("Essay Workbook 4E", 5000), ("표에 없는 규격", 1234)]
    assert wb["발주서"]["I8"].value == "Essay Workbook 4E"


def test_generate_blocks_on_any_problem(settings):
    rows = [("송파", "모르는 교재", 3), ("없는분원", "Voca Smart", 1), ("송파", "표에 없는 규격", 2), ("송파", "Voca Smart", 0)]
    with pytest.raises(service.QuarterlyOrderError) as e:
        service.generate(_req(rows, campus_text=" ", due_date=""), settings)
    errors = e.value.errors
    assert "'모르는 교재' 교재명을 찾을 수 없어서 다음으로 진행할 수 없습니다." in errors
    assert any("'없는분원' 분원" in m for m in errors)
    assert any("'표에 없는 규격' 의 단가" in m for m in errors)
    assert any("부수" in m for m in errors) and any("납기일자" in m for m in errors) and any("납품학원" in m for m in errors)


@pytest.mark.parametrize("typed", ["abc", "0", -5])
def test_generate_rejects_bad_typed_price(settings, typed):
    with pytest.raises(service.QuarterlyOrderError) as e:
        service.generate(_req(prices={"Voca Smart": typed}), settings)
    assert e.value.errors == ["'Voca Smart' 의 단가를 입력해 주세요 (1 이상의 숫자)."]


@pytest.mark.parametrize("blank", ["", "  ", None])
def test_blank_typed_price_falls_back_to_auto_quote(settings, blank):
    doc = service.build_doc(_req(prices={"Voca Smart": blank}), settings)
    line = next(l for n in doc.notes for l in n.lines if l.name == "Voca Smart")
    assert line.price == quote(next(b for b in settings["quarterly_slots"][0]["books"] if b["name"] == "Voca Smart"),
                               settings["quarterly_price_rules"])


def test_many_books_grow_delivery_rows(settings):
    s = copy.deepcopy(settings)
    s["quarterly_slots"][0]["books"] = [{"name": f"교재 {i}", "size": "210*297", "inner_paper": "80g 미색모조",
                                         "inner_print": "양면 2도", "mono": 96, "pages": 96} for i in range(12)]
    s = validate_settings(s)
    wb = load_workbook(BytesIO(service.generate(_req([("송파", f"교재 {i}", i + 1) for i in range(12)]), s)[0]))
    note = wb["납품서_송파"]
    assert note["A21"].value == "합계" and note["C21"].value == "=SUM(C9:C20)"


# ───────── API ─────────

def test_page_and_menu(client):
    res = client.get("/quarterly-order")
    assert res.status_code == 200 and "분기발주서" in res.text and "/static/js/quarterly_order.js" in res.text
    assert 'href="/quarterly-order"' in client.get("/").text
    assert "분기발주서 교재정보" in client.get("/order-settings").text


def test_api_slots_and_parse_books(client):
    data = client.get("/api/quarterly-order/slots").json()
    assert data["slots"] == [{"id": "s271", "year": 2027, "quarter": 1, "label": "2027년 1분기", "count": 5}] and data["today"]
    res = client.post("/api/quarterly-order/parse-books", files={"file": ("b.csv", BOOK_CSV.encode("utf-8"), "text/csv")})
    assert res.status_code == 200 and len(res.json()["books"]) == 5
    res = client.post("/api/quarterly-order/parse-books", files={"file": ("b.csv", b"a,b\n1,2\n", "text/csv")})
    assert res.status_code == 422 and res.json()["errors"]


def test_api_scan_then_generate(client):
    files = {"file": ("추가.xlsx", additional_xlsx([*ROWS, ("송파", "Essay Workbok 4E", 2)]), "application/octet-stream")}
    res = client.post("/api/quarterly-order/scan", files=files, data={"slot_id": "s271", "kind": "additional"})
    assert res.status_code == 200
    scan = res.json()
    body = {"slot_id": "s271", "received_date": "2026-12-18", "due_date": "2026-12-22", "campus_text": "송파, 일산",
            "rows": scan["rows"], "book_map": {}, "prices": {}}
    res = client.post("/api/quarterly-order/generate", json=body)
    assert res.status_code == 422
    assert res.json()["errors"] == ["'Essay Workbok 4E' 교재명을 찾을 수 없어서 다음으로 진행할 수 없습니다."]

    body["book_map"] = {"Essay Workbok 4E": "Essay Workbook 4E"}
    res = client.post("/api/quarterly-order/generate", json=body)
    assert res.status_code == 200 and "filename*=UTF-8''" in res.headers["content-disposition"]
    wb = load_workbook(BytesIO(res.content))
    assert wb["발주서"]["J9"].value == 10            # Essay Workbook 4E (NO 2): 8 + 2


def test_api_scan_errors(client):
    files = {"file": ("최초.xlsx", additional_xlsx(ROWS), "application/octet-stream")}
    res = client.post("/api/quarterly-order/scan", files=files, data={"slot_id": "s271", "kind": "initial"})
    assert res.status_code == 422 and "최초발주 양식" in res.json()["errors"][0]


def test_job_no_is_kept_as_text_and_optional(settings):
    ws = load_workbook(BytesIO(service.generate(_req(job_no=" 00123 "), settings)[0]))["발주서"]
    assert ws["N2"].value == "00123"                                  # 앞자리 0 보존, 앞뒤 공백만 제거
    ws = load_workbook(BytesIO(service.generate(_req(), settings)[0]))["발주서"]
    assert ws["N2"].value is None
    note = load_workbook(BytesIO(service.generate(_req(), settings)[0]))["납품서_송파"]
    assert note["E2"].value is None


def test_initial_kind_fixes_campus_and_lists_every_book_in_settings_order(settings):
    rows = [("송파", "Voca Smart", 20), ("송파", "Essay Workbook 4E", 8)]
    req = _req(rows, kind="initial", campus_text="송파", prices={"표에 없는 규격": "777"})
    xlsx, _ = service.generate(req, settings)
    wb = load_workbook(BytesIO(xlsx))
    assert wb["발주서"]["C4"].value == "최선전분원"                    # 브라우저 값과 무관하게 고정
    note = wb["납품서_송파"]
    names = [b["name"] for b in settings["quarterly_slots"][0]["books"]]
    assert [note.cell(9 + i, 2).value for i in range(len(names))] == names     # 설정(교재정보) 순서, 전 교재
    by = {note.cell(r, 2).value: r for r in range(9, 9 + len(names))}
    ordered, unordered = by["Voca Smart"], by["E4 Heracules Winter Coach"]
    assert note.cell(ordered, 3).value == 20 and note.cell(ordered, 6).value == f"=C{ordered}*E{ordered}"
    # 주문 없는 교재: 수량·공급액 칸은 완전 공란, 페이지·단가는 그대로
    assert note.cell(unordered, 3).value is None and note.cell(unordered, 6).value is None
    assert note.cell(unordered, 4).value == 96 and note.cell(unordered, 5).value
    assert note.cell(by["표에 없는 규격"], 5).value == 777           # 단가표에 없어도 입력값이 있으면 사용
    assert wb["발주서"].max_row == 10                              # 발주서는 주문한 교재 2줄 + 합계


def test_initial_kind_does_not_require_price_for_unordered_book(settings):
    rows = [("송파", "Voca Smart", 20)]
    xlsx, _ = service.generate(_req(rows, kind="initial"), settings)       # '표에 없는 규격' 단가 없음 → 오류 아님
    note = load_workbook(BytesIO(xlsx))["납품서_송파"]
    assert note["C14"].value == "=SUM(C9:C13)" and note.cell(13, 2).value == "표에 없는 규격" and note.cell(13, 5).value is None
