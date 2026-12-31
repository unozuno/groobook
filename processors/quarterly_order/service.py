"""분기발주서: 발주 엑셀 확인(scan) → 엑셀 생성(generate).

서버에 중간 상태를 두지 않는다. scan 이 돌려준 줄(rows)을 화면이 들고 있다가, 사용자가 고친
교재명 대응(book_map)·단가(prices)와 함께 generate 로 다시 보내면 처음부터 전부 다시 검증한다.
"""
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from processors.quarterly_order.books import BookFileError, book_index, find_book, parse_count, suggest
from processors.quarterly_order.builder import CampusNote, NoteLine, OrderLine, QuarterlyDoc, build_workbook
from processors.quarterly_order.campuses import campus_index, resolve
from processors.quarterly_order.models import slot_label
from processors.quarterly_order.parse_orders import OrderRow, parse_order_file
from processors.quarterly_order.pricing import quote


class QuarterlyOrderError(ValueError):
    """사람이 읽을 수 있는 한국어 메시지 목록 (하나라도 있으면 파일을 만들지 않는다)."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class RowIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campus: str = ""
    book: str = ""
    qty: Any = None


class GenerateIn(BaseModel):
    """POST /api/quarterly-order/generate 본문."""
    model_config = ConfigDict(extra="forbid")

    slot_id: str = ""
    received_date: str = ""
    due_date: str = ""
    campus_text: str = ""
    kind: Literal["additional", "initial"] = "additional"    # 발주 유형 (최초발주는 납품학원 고정 · 납품서에 전 교재)
    job_no: str = ""                        # 작업번호 (문자열 — 앞자리 0 보존)
    rows: list[RowIn] = Field(default_factory=list)
    book_map: dict[str, str] = Field(default_factory=dict)    # 발주 엑셀의 교재명 → 등록된 교재명
    prices: dict[str, Any] = Field(default_factory=dict)   # 등록된 교재명 → 단가


INITIAL_CAMPUS_TEXT = "최선전분원"      # 최초발주의 납품학원 (발주서 4행 · 발주집계 분원)


def book_missing_message(name: str) -> str:
    return f"'{name}' 교재명을 찾을 수 없어서 다음으로 진행할 수 없습니다."


def campus_missing_message(name: str) -> str:
    return f"'{name}' 분원을 주소록(캠퍼스명·약칭)에서 찾을 수 없어서 다음으로 진행할 수 없습니다."


def slot_summaries(settings: dict) -> list[dict]:
    return [{"id": s["id"], "year": s["year"], "quarter": s["quarter"],
             "label": slot_label(s["year"], s["quarter"]), "count": len(s["books"])}
            for s in sorted(settings.get("quarterly_slots", []), key=lambda s: (-s["year"], -s["quarter"]))]


def _find_slot(slot_id: str, settings: dict) -> dict:
    for s in settings.get("quarterly_slots", []):
        if s["id"] == slot_id:
            return s
    raise QuarterlyOrderError(["분기를 선택해 주세요. (설정 → 분기발주서 → 교재정보에서 먼저 등록합니다)"])


def scan(file_bytes: bytes, filename: str, kind: str, slot_id: str, settings: dict) -> dict:
    """발주 엑셀을 읽고 분원·교재 매칭 결과를 돌려준다 (파일은 만들지 않음)."""
    slot = _find_slot(slot_id, settings)
    if not slot["books"]:
        raise QuarterlyOrderError([f"{slot_label(slot['year'], slot['quarter'])} 에 등록된 교재가 없습니다."])
    try:
        rows = parse_order_file(file_bytes, filename, kind)
    except BookFileError as exc:
        raise QuarterlyOrderError(exc.errors) from exc

    books = slot["books"]
    b_index = book_index(books)
    c_index = campus_index(settings.get("address_book", []))
    rules = settings.get("quarterly_price_rules", [])

    campus_out: dict[str, dict] = {}
    book_out: dict[str, dict] = {}
    for row in rows:
        c = campus_out.get(row.campus)
        if c is None:
            entry = resolve(row.campus, c_index)
            c = campus_out[row.campus] = {"raw": row.campus, "name": entry["name"] if entry else None, "qty": 0}
        c["qty"] += row.qty
        b = book_out.get(row.book)
        if b is None:
            found = find_book(row.book, b_index)
            b = book_out[row.book] = {"raw": row.book, "matched": found["name"] if found else None, "qty": 0,
                                      "candidates": [] if found else suggest(row.book, books)}
        b["qty"] += row.qty

    return {
        "slot": {"id": slot["id"], "label": slot_label(slot["year"], slot["quarter"])},
        "rows": [{"campus": r.campus, "book": r.book, "qty": r.qty} for r in rows],
        "campuses": list(campus_out.values()),
        "books": list(book_out.values()),
        "slot_books": [{"name": b["name"], "pages": b["pages"], "size": b["size"], "inner_paper": b["inner_paper"],
                        "inner_print": b["inner_print"], "auto_price": quote(b, rules)} for b in books],
    }


def _parse_date(value: str, label: str, errors: list[str]) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        errors.append(f"{label}를 입력해 주세요.")
        return None


def _parse_price(value) -> int | None:
    ok, num = parse_count(value)
    return num if ok and num else None


def build_doc(req: GenerateIn, settings: dict) -> QuarterlyDoc:
    """요청 전체를 다시 검증해 문서 모델을 만든다. 문제가 하나라도 있으면 QuarterlyOrderError."""
    slot = _find_slot(req.slot_id, settings)
    errors: list[str] = []
    received = _parse_date(req.received_date, "접수일자", errors)
    due = _parse_date(req.due_date, "납기일자", errors)
    campus_text = INITIAL_CAMPUS_TEXT if req.kind == "initial" else req.campus_text.strip()
    if not campus_text:
        errors.append("납품학원을 입력해 주세요.")
    if not req.rows:
        errors.append("발주 내용이 없습니다. 발주 엑셀을 다시 올려 주세요.")

    books = {b["name"]: b for b in slot["books"]}
    b_index = book_index(slot["books"])
    c_index = campus_index(settings.get("address_book", []))
    book_map = {k.strip(): v for k, v in req.book_map.items()}

    order_qty: dict[str, int] = {}                 # 등록 교재명 → 합산 수량 (처음 나온 순서)
    by_campus: dict[str, dict[str, int]] = {}      # 캠퍼스명 → {등록 교재명: 수량}
    entries: dict[str, dict] = {}
    missing_books, missing_campuses = [], []
    for i, raw in enumerate(req.rows, start=1):
        ok, qty = parse_count(raw.qty)
        if not ok or not qty:
            errors.append(f"발주 내용 {i}번째 줄({raw.campus} · {raw.book}): 부수가 1 이상의 숫자가 아닙니다.")
            continue
        row = OrderRow(raw.campus.strip(), raw.book.strip(), qty)
        entry = resolve(row.campus, c_index)
        if entry is None and row.campus not in missing_campuses:
            missing_campuses.append(row.campus)
        book = find_book(book_map.get(row.book) or row.book, b_index)
        if book is None and row.book not in missing_books:
            missing_books.append(row.book)
        if entry is None or book is None:
            continue
        entries[entry["name"]] = entry
        order_qty[book["name"]] = order_qty.get(book["name"], 0) + qty
        per = by_campus.setdefault(entry["name"], {})
        per[book["name"]] = per.get(book["name"], 0) + qty

    errors += [campus_missing_message(c) for c in missing_campuses]
    errors += [book_missing_message(b) for b in missing_books]

    rules = settings.get("quarterly_price_rules", [])
    prices: dict[str, int] = {}
    for name in order_qty:
        typed = req.prices.get(name)       # 비우면(None·'') 단가표로 계산한 자동 단가를 쓴다
        blank = typed is None or (isinstance(typed, str) and not typed.strip())
        price = quote(books[name], rules) if blank else _parse_price(typed)
        if price is None:
            errors.append(f"'{name}' 의 단가를 입력해 주세요 (1 이상의 숫자).")
        else:
            prices[name] = price
    if errors:
        raise QuarterlyOrderError(errors)

    # 발주서·납품서 줄 순서: 교재정보의 NO 오름차순 (NO 가 없으면 뒤로, 같으면 처음 나온 순서)
    order_names = sorted(order_qty, key=lambda n: (books[n].get("no") is None, books[n].get("no") or 0))
    notes = []
    book_order = [a["name"] for a in settings.get("address_book", [])]
    for campus in sorted(by_campus, key=book_order.index):    # 납품서 시트는 주소록 순서
        entry, per = entries[campus], by_campus[campus]
        if req.kind == "initial":      # 설정(교재정보) 순서대로 해당 분기 전 교재. 주문 없는 교재는 수량 None
            lines = [NoteLine(b["name"], per.get(b["name"]), b["pages"], _any_price(b, prices, req.prices, rules))
                     for b in slot["books"]]
        else:
            lines = [NoteLine(n, per[n], books[n]["pages"], prices[n]) for n in order_names if n in per]
        aliases = entry.get("aliases") or []
        notes.append(CampusNote(campus, entry.get("address", ""), entry.get("contact", ""),
                                aliases[0] if aliases else campus, lines))
    return QuarterlyDoc(slot["year"], slot["quarter"], received, due, campus_text,
                        [OrderLine(books[n], order_qty[n]) for n in order_names], notes, str(req.job_no or "").strip())


def _any_price(book: dict, prices: dict[str, int], typed: dict, rules: list) -> int | None:
    """주문한 교재는 검증된 단가, 주문 없는 교재는 입력값 > 자동 단가 (없으면 None — 오류 아님)."""
    if book["name"] in prices:
        return prices[book["name"]]
    return _parse_price(typed.get(book["name"])) or quote(book, rules)


class ReflectTargets(BaseModel):
    estimate: bool = True      # 견적서 파일: 납품서 시트 붙이기 + 수량·금액 집계
    summary: bool = True       # 발주집계 파일: '기타집계' 시트에 한 줄씩 입력


class ReflectIn(GenerateIn):
    """POST /api/quarterly-order/reflect 본문 = generate 본문 + targets + dry_run."""
    targets: ReflectTargets = Field(default_factory=ReflectTargets)
    dry_run: bool = True


def reflect(req: ReflectIn, settings: dict) -> dict:
    """생성 후 파일 반영 (dry_run 이면 계획만). 견적서·발주집계는 서로 독립적으로 처리한다."""
    from processors.quarterly_order import estimate, summary   # 저장 도구(openpyxl)는 필요할 때만 불러온다
    doc = build_doc(req, settings)
    items = []
    if req.targets.estimate:
        items += estimate.reflect(doc, settings, req.dry_run).as_dict()["items"]
    if req.targets.summary:
        items += summary.reflect(doc, settings, req.dry_run).as_dict()["items"]
    return {"items": items}


def generate(req: GenerateIn, settings: dict) -> tuple[bytes, str]:
    """(xlsx 바이트, 파일명). 파일명 = `YYMMDD(접수일자) 그루북 최선 N분기 교재발주.xlsx`."""
    doc = build_doc(req, settings)
    return build_workbook(doc), f"{doc.received_date:%y%m%d} 그루북 최선 {doc.quarter}분기 교재발주.xlsx"
