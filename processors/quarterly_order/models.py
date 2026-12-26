"""분기발주서 설정 스키마 (Pydantic) — 공통설정 JSON 의 quarterly_slots / quarterly_price_rules 항목."""
import re
import unicodedata
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def norm_text(value: str) -> str:
    """비교용: NFC + 모든 공백 제거 + 대소문자 무시."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", value or "")).casefold()


def norm_size(value: str) -> str:
    """규격 비교용: 210×297 / 210x297 / 210 * 297 을 모두 같게 본다."""
    return re.sub(r"[×xX]", "*", norm_text(value))


def slot_label(year: int, quarter: int) -> str:
    return f"{year}년 {quarter}분기"


class QuarterlyBook(BaseModel):
    """교재 한 권의 사양 — 발주서 표의 A~N열(발주수량 J열 제외)."""
    model_config = ConfigDict(extra="forbid")

    no: Optional[int] = None
    size: str = ""            # B 규격
    binding: str = ""         # C 제본
    inner_paper: str = ""     # D 내지 용지
    inner_print: str = ""     # E 내지 색도
    cover_paper: str = ""     # F 표지 용지
    cover_print: str = ""     # G 표지 색도
    coating: str = ""         # H 코팅
    name: str = Field(min_length=1)   # I 교재명
    mono: Optional[int] = Field(default=None, ge=0)     # K 1도
    insert: Optional[int] = Field(default=None, ge=0)   # L 청간지
    color: Optional[int] = Field(default=None, ge=0)    # M 4도
    pages: Optional[int] = Field(default=None, ge=0)    # N 페이지합계

    @model_validator(mode="after")
    def _clean(self):
        for f in ("size", "binding", "inner_paper", "inner_print", "cover_paper", "cover_print", "coating", "name"):
            setattr(self, f, (getattr(self, f) or "").strip())
        if not self.name:
            raise ValueError("교재명이 비어 있습니다.")
        if self.pages is None:
            parts = [v for v in (self.mono, self.insert, self.color) if v is not None]
            self.pages = sum(parts) if parts else None
        return self


class QuarterlySlot(BaseModel):
    """한 분기의 교재정보 묶음 (예: 2027년 1분기)."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    year: int = Field(ge=2000, le=2100)
    quarter: int = Field(ge=1, le=4)
    books: list[QuarterlyBook] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_books(self):
        seen: set[str] = set()
        for b in self.books:
            key = norm_text(b.name)
            if key in seen:
                raise ValueError(f"{slot_label(self.year, self.quarter)}: 교재명이 중복됩니다: {b.name}")
            seen.add(key)
        return self


class QuarterlyPriceRule(BaseModel):
    """단가 = 페이지합계 × rate + base. 조건이 모두 맞는 첫 줄을 쓴다 (빈 목록 = 무엇이든)."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    sizes: list[str] = Field(default_factory=list)
    papers: list[str] = Field(default_factory=list)
    prints: list[str] = Field(default_factory=list)
    page_min: Optional[int] = Field(default=None, ge=0)
    page_max: Optional[int] = Field(default=None, ge=0)
    rate: int = Field(ge=0)
    base: int = Field(default=0, ge=0)

    @field_validator("sizes", "papers", "prints")
    @classmethod
    def _clean_list(cls, v):
        return [s.strip() for s in v if s and s.strip()]

    @model_validator(mode="after")
    def _range(self):
        if self.page_min is not None and self.page_max is not None and self.page_min > self.page_max:
            raise ValueError("분기발주서 단가정보: 페이지 시작이 끝보다 큰 줄이 있습니다.")
        return self
