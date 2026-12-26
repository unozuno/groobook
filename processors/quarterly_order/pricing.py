"""분기발주서 단가: 규격·내지 용지·내지 색도·페이지 범위가 맞는 첫 줄의 '페이지합계 × rate + base'."""
from processors.quarterly_order.models import norm_size, norm_text


def _in(value: str, allowed: list[str], norm) -> bool:
    return not allowed or norm(value) in {norm(a) for a in allowed}


def quote(book: dict, rules: list[dict]) -> int | None:
    """교재의 자동 단가. 맞는 줄이 없거나 페이지합계를 모르면 None."""
    pages = book.get("pages")
    if not pages:
        return None
    for r in rules:
        if not _in(book.get("size", ""), r.get("sizes") or [], norm_size):
            continue
        if not _in(book.get("inner_paper", ""), r.get("papers") or [], norm_text):
            continue
        if not _in(book.get("inner_print", ""), r.get("prints") or [], norm_text):
            continue
        if r.get("page_min") is not None and pages < r["page_min"]:
            continue
        if r.get("page_max") is not None and pages > r["page_max"]:
            continue
        return pages * r["rate"] + (r.get("base") or 0)
    return None
