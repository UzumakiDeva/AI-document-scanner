"""Date helpers: parse the printed formats to ISO (YYYY-MM-DD / YYYY-MM)."""
import re
from datetime import date

_MON = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DMY = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def parse_date(s: str | None) -> date | None:
    """'05 Oct 2026' or '2026-10-05' -> date; None if not a real date."""
    if not s:
        return None
    m = _ISO.search(s)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = _DMY.search(s)
        if m and m[2].lower() in _MON:
            return date(int(m[3]), _MON[m[2].lower()], int(m[1]))
    except ValueError:
        pass
    return None


def iso(s: str | None) -> str | None:
    d = parse_date(s)
    return d.isoformat() if d else None


def month(s: str | None) -> str | None:
    d = parse_date(s)
    return d.strftime("%Y-%m") if d else None


def valid_iso_date(s) -> bool:
    return isinstance(s, str) and bool(_ISO.fullmatch(s)) and parse_date(s) is not None


def valid_iso_month(s) -> bool:
    return isinstance(s, str) and bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s))
