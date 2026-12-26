"""발주 엑셀의 분원명(약칭) → 공통설정 주소록 항목."""
from processors.quarterly_order.models import norm_text


def campus_index(address_book: list[dict]) -> dict[str, dict]:
    """캠퍼스명과 약칭 모두로 찾을 수 있는 색인 (공백·대소문자 무시)."""
    index: dict[str, dict] = {}
    for entry in address_book:
        for key in [entry.get("name", ""), *(entry.get("aliases") or [])]:
            if key and key.strip():
                index.setdefault(norm_text(key), entry)
    return index


def resolve(name: str, index: dict[str, dict]) -> dict | None:
    return index.get(norm_text(name))
