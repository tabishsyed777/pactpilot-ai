"""Deterministic date and currency/amount parsing utilities."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)

DATE_PATTERN = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|"
    rf"(?:{MONTH_NAMES})\.?\s+\d{{1,2}},?\s+\d{{4}})\b",
    re.IGNORECASE,
)

CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
}

AMOUNT_PATTERN = re.compile(
    r"(?:(?P<prefix_code>USD|EUR|GBP|CAD|AUD)\s*(?P<symbol1>[$€£])?\s*(?P<num1>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?))"
    r"|"
    r"(?:(?P<symbol2>[$€£])\s*(?P<num2>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?:\s*(?P<suffix_code>USD|EUR|GBP|CAD|AUD))?)",
    re.IGNORECASE,
)

DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%B %d, %Y",
    "%B %d %Y",
    "%b %d, %Y",
    "%b %d %Y",
    "%b. %d, %Y",
)


@dataclass(frozen=True)
class ParsedDate:
    """Extracted and normalized date mention."""

    raw_text: str
    date_iso: str


@dataclass(frozen=True)
class ParsedAmount:
    """Extracted and normalized monetary amount."""

    raw_text: str
    amount: float
    currency: str


def normalize_date(raw_text: str) -> str | None:
    """Convert common date strings into ISO YYYY-MM-DD format."""
    cleaned = re.sub(r"\s+", " ", raw_text.strip()).replace("Sept ", "Sep ")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def extract_dates(text: str) -> list[ParsedDate]:
    """Extract all recognized dates from contract text in order of appearance."""
    results: list[ParsedDate] = []
    seen: set[tuple[str, str]] = set()
    for match in DATE_PATTERN.finditer(text):
        raw = match.group(0)
        iso = normalize_date(raw)
        if iso and (raw, iso) not in seen:
            seen.add((raw, iso))
            results.append(ParsedDate(raw_text=raw, date_iso=iso))
    return results


def extract_amounts(text: str) -> list[ParsedAmount]:
    """Extract monetary amounts and currencies from contract text."""
    results: list[ParsedAmount] = []
    for match in AMOUNT_PATTERN.finditer(text):
        raw = match.group(0).strip()
        num_str = match.group("num1") or match.group("num2")
        if not num_str:
            continue
        amount = float(num_str.replace(",", ""))
        code = match.group("prefix_code") or match.group("suffix_code")
        symbol = match.group("symbol1") or match.group("symbol2")
        currency = code.upper() if code else CURRENCY_SYMBOL_MAP.get(symbol or "", "USD")
        results.append(ParsedAmount(raw_text=raw, amount=amount, currency=currency))
    return results
