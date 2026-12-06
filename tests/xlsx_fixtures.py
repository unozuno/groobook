"""반영 기능 테스트용 가짜 청구서·마케팅팀 엑셀을 코드로 만든다 (실제 파일은 저장소에 없음)."""
import io
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L

MARKETING_CAMPUSES = ["대치본원", "대치본원 S관", "분당캠퍼스", "평촌캠퍼스", "수원캠퍼스"]
BLOCK_HEADERS = ["일자", "제품명", "부수", "페이지", "단가", "금액"]
DATA_FIRST, DATA_LAST, TOTAL_ROW = 4, 47, 48


def _png_bytes() -> bytes:
    from PIL import Image as PILImage
    buf = io.BytesIO()
    PILImage.new("RGB", (12, 8), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


NOTE_FORMAT = '@\\ "납""품"'      # 참조1 견적서의 비고 칸 서식
ESTIMATE_HEADER_ROW, ESTIMATE_FIRST, ESTIMATE_LAST = 12, 13, 22
ITEM_MERGES = [("B", "C"), ("D", "E"), ("G", "H"), ("I", "J"), ("K", "M"), ("N", "O")]


def build_estimate(ws, filled: int = 0, existing_sheets=()) -> None:
    """참조1 견적서와 같은 모양: 12행 머리글, 13~22행 품목 줄(병합), 23행 구분 병합줄,
    24~26 제작사양, 28~30 합계 수식, 31~35 안내문, 인쇄영역 A1:O35, 이미지 1개."""
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws["B1"] = "견  적  서"
    ws["B1"].font = Font(size=20, bold=True)
    ws.merge_cells("B1:F1")
    ws["D4"] = "최선어학원 분당캠퍼스"
    ws["D5"] = "=VLOOKUP(D4,[1]팀장!$A$2:$D$30,2,0)"
    ws["J10"] = "=SUM(G13:H22)"
    ws["M10"] = "=K30"
    for col, text in (("B", "품목"), ("D", "적요"), ("F", "페이지"), ("G", "수량"), ("I", "단가"), ("K", "금액"), ("N", "비고")):
        ws[f"{col}{ESTIMATE_HEADER_ROW}"] = text
    for r in range(ESTIMATE_HEADER_ROW, ESTIMATE_LAST + 1):
        for a_, b_ in ITEM_MERGES:
            ws.merge_cells(f"{a_}{r}:{b_}{r}")
        for c in range(2, 16):
            ws.cell(r, c).border = box
        ws.row_dimensions[r].height = 22.5 if r < 15 else 20.5
        ws[f"N{r}"].number_format = NOTE_FORMAT        # 참조1 과 같이 비고는 '월/일' 만 넣고 서식이 ' 납품' 을 붙인다
    for i, name in enumerate(existing_sheets[:filled]):
        r = ESTIMATE_FIRST + i
        ws[f"B{r}"], ws[f"D{r}"] = "소모품", f"기존 제품 {i + 1}"
        ws[f"G{r}"], ws[f"K{r}"] = f"='{name}'!C17", f"='{name}'!F17"
        ws[f"N{r}"] = "10/8"
    ws.merge_cells("B23:O23")
    ws["D24"], ws["F24"] = "표  지", "아트지 250g"
    ws.merge_cells("D24:E24")
    ws.merge_cells("F24:O24")
    ws.merge_cells("B24:C26")
    ws["D28"] = "공 급 가"
    ws["I28"] = "=SUM(K13:M22)"
    ws["K28"] = "=I28"
    ws["K29"] = "=K28*0.1"
    ws["K30"] = "=SUM(K28:M29)"
    for r in (28, 29, 30):
        ws.merge_cells(f"K{r}:M{r}")
        ws.row_dimensions[r].height = 20.5
    ws["B31"] = "* 안내문"
    ws.merge_cells("B31:O35")
    ws.row_dimensions[27].height = 6.75
    ws.row_dimensions[31].height = 16.5
    ws.print_area = "A1:O35"
    ws.column_dimensions["B"].width = 18
    ws.add_image(Image(io.BytesIO(_png_bytes())), "N6")


def make_invoice(path: Path, existing_sheets=("1008내신블랭크",)) -> Path:
    """견적서(참조1 모양: 이미지·병합·수식·기존 납품서 1줄) + 기존 납품서 시트들."""
    wb = Workbook()
    ws = wb.active
    ws.title = "견적서"
    build_estimate(ws, filled=1, existing_sheets=list(existing_sheets))
    for name in existing_sheets:
        s = wb.create_sheet(name)
        s["A1"] = "납   품   명   세   서"
        s["B9"] = "기존 제품"
        s["C9"] = 54
        s["E9"] = 1980
        s["F9"] = '=IF(C9>0,C9*E9,"")'
        s["C17"] = "=SUM(C9:C16)"
        s.merge_cells("A1:F1")
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def add_excel_style_external_link(path: Path, drawing_comment: str = "") -> Path:
    """엑셀이 저장한 모양의 외부 링크(관계 2개: rId1 상대경로 + rId2 절대경로, alternateUrls)를 zip 패치로 추가한다.
    drawing_comment 가 있으면 그림 XML 끝에 주석을 붙여 '원본 바이트'를 구분할 수 있게 한다."""
    import zipfile
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    files["xl/externalLinks/externalLink1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="xxl21" '
        'xmlns:xxl21="http://schemas.microsoft.com/office/spreadsheetml/2021/extlinks2021">'
        f'<externalBook xmlns:r="{ns}" r:id="rId1"><xxl21:alternateUrls><xxl21:absoluteUrl r:id="rId2"/>'
        '</xxl21:alternateUrls><sheetNames><sheetName val="팀장"/></sheetNames></externalBook></externalLink>').encode()
    files["xl/externalLinks/_rels/externalLink1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId2" Type="{ns}/externalLinkPath" Target="file:///C:\\Users\\a\\주소록.xlsx" TargetMode="External"/>'
        f'<Relationship Id="rId1" Type="{ns}/externalLinkPath" Target="주소록.xlsx" TargetMode="External"/>'
        '</Relationships>').encode()
    wbx = files["xl/workbook.xml"].decode()
    wbx = wbx.replace("</sheets>", f'</sheets><externalReferences><externalReference xmlns:r="{ns}" r:id="rId99"/></externalReferences>', 1)
    files["xl/workbook.xml"] = wbx.encode()
    rels = files["xl/_rels/workbook.xml.rels"].decode().replace(
        "</Relationships>", f'<Relationship Id="rId99" Type="{ns}/externalLink" Target="externalLinks/externalLink1.xml"/></Relationships>')
    files["xl/_rels/workbook.xml.rels"] = rels.encode()
    ct = files["[Content_Types].xml"].decode().replace(
        "</Types>", '<Override PartName="/xl/externalLinks/externalLink1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.externalLink+xml"/></Types>')
    files["[Content_Types].xml"] = ct.encode()
    if drawing_comment:
        files["xl/drawings/drawing1.xml"] += f"<!--{drawing_comment}-->".encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return path


def make_marketing(path: Path, rows: dict | None = None, campuses=None) -> Path:
    """소모품출고내역(학원별 6열 구역, 2행 병합 머리글, 3행 머리글, 48행 합계) + 재고 LIST.
    rows: {학원명: [(date, 제품명, 부수, 페이지, 단가, 금액), ...]}"""
    campuses = campuses or MARKETING_CAMPUSES
    rows = rows or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "소모품출고내역"
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, name in enumerate(campuses):
        c0 = 1 + i * 6
        ws.merge_cells(start_row=2, start_column=c0, end_row=2, end_column=c0 + 5)
        ws.cell(2, c0, name).alignment = Alignment(horizontal="center")
        for k, h in enumerate(BLOCK_HEADERS):
            ws.cell(3, c0 + k, h)
        for r in range(DATA_FIRST, DATA_LAST + 1):
            ws.cell(r, c0).number_format = 'mm"월"\\ dd"일"'
            for k in range(6):
                ws.cell(r, c0 + k).border = box
            for k in (2, 3, 4, 5):
                ws.cell(r, c0 + k).number_format = '_-* #,##0_-;\\-* #,##0_-;_-* "-"_-;_-@_-'
        ws.cell(TOTAL_ROW, c0, "합계")
        for k in (2, 5):
            col = L(c0 + k)
            ws.cell(TOTAL_ROW, c0 + k, f"=SUM({col}{DATA_FIRST}:{col}{DATA_LAST})")
        for r, line in enumerate(rows.get(name, []), start=DATA_FIRST):
            for k, v in enumerate(line):
                ws.cell(r, c0 + k, v)
    ws.freeze_panes = "G4"
    ws2 = wb.create_sheet("재고 LIST")
    ws2["A1"] = "재고"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def make_desktop(root: Path, year=2026, month=11, invoice_campuses=("분당캠퍼스",),
                 marketing_rows=None, with_marketing=True) -> Path:
    """root 를 바탕화면으로 가정하고 청구서 폴더·파일과 마케팅팀 파일을 만든다."""
    folder = root / f"{year}년 {month:02d}월 매출청구서_소모품"
    for c in invoice_campuses:
        make_invoice(folder / f"{year}년 {month:02d}월 {c} 청구서_소모품.xlsx")
    if with_marketing:
        make_marketing(root / f"{year}년 {month:02d}월 소모품 제작내역_Marketing팀.xlsx", marketing_rows)
    return root


D = datetime(2026, 11, 27)


def make_summary(path: Path, rows: list | None = None, sheet: str = "기타집계") -> Path:
    """발주집계(N월).xlsx — 기타집계 시트(머리글 3~4행, 5행 합계 수식, 데이터 6행~) + 고등집계."""
    wb = Workbook()
    wb.active.title = "고등집계"
    ws = wb.create_sheet(sheet)
    ws["A1"] = "중등 및 기타"
    for c, h in enumerate(["일자", "분원", "학년", "구분", "규격", "제본", "용지", "표지no", "학교", "교재명", "본문No", "수량"], start=1):
        ws.cell(3, c, h)
    ws["L5"] = "=SUM(L6:L629)"
    for r, line in enumerate(rows or [], start=6):
        for c, v in enumerate(line, start=1):
            ws.cell(r, c, v)
    ws["R197"] = 1                                   # 표 바깥 잡값 (무시되어야 함)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
