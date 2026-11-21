"""State base sales-tax rates, read from a published table. Nothing here is typed from memory.

Source   Tax Foundation, "State and Local Sales Tax Rates, 2026", table "State & Local Sales Tax Rates as of
         January 1, 2026", column "State Sales Tax Rate": https://taxfoundation.org/data/all/state/sales-tax-rates/
Recheck  Tax Foundation, "State and Local Sales Tax Rates, Midyear 2026", table "State & Local Sales Tax Rates as
         of July 1, 2026", column "State Tax Rate":
         https://taxfoundation.org/data/all/state/2026-sales-tax-rates-midyear/
         That table prints two decimals; all 51 rows equal the January rates rounded to two decimals.
Fetched  2026-11-21. RATES below was written by parsing the saved page with rates_in(); each value is the
         percentage exactly as the January table prints it.

What the source's own notes say about these figures:
  California, Utah and Virginia: the figure includes a mandatory statewide local add-on (1.25%, 1.25%, 1%).
  Alaska, Delaware, Montana, New Hampshire and Oregon: no state-level sales tax (Alaska allows local ones).
  Hawaii, New Mexico and South Dakota: broad-based taxes that also reach many business services.
Local (city, county, district) tax and category exemptions are not in this table and not in the estimate.

Check a fresh copy of the page against this table:
  curl -sL https://taxfoundation.org/data/all/state/sales-tax-rates/ -o /tmp/rates.html
  .venv/bin/python -m app.estimate rates /tmp/rates.html
"""
import re
from html.parser import HTMLParser

from app.estimate.states import STATES

SOURCE = "https://taxfoundation.org/data/all/state/sales-tax-rates/"
AS_OF = "2026-01-01"
TABLE_HEADING = "State & Local Sales Tax Rates as of January 1, 2026"
RECHECK_SOURCE = "https://taxfoundation.org/data/all/state/2026-sales-tax-rates-midyear/"
RECHECK_AS_OF = "2026-07-01"
RECHECK_HEADING = "State & Local Sales Tax Rates as of July 1, 2026"
FETCHED_ON = "2026-11-21"

# BEGIN RATES (percent, as printed by the source)
RATES: dict[str, str] = {
    "AL": "4.00", "AK": "0.00", "AZ": "5.60", "AR": "6.50", "CA": "7.25", "CO": "2.90",
    "CT": "6.35", "DE": "0.00", "FL": "6.00", "GA": "4.00", "HI": "4.00", "ID": "6.00",
    "IL": "6.25", "IN": "7.00", "IA": "6.00", "KS": "6.50", "KY": "6.00", "LA": "5.00",
    "ME": "5.50", "MD": "6.00", "MA": "6.25", "MI": "6.00", "MN": "6.875", "MS": "7.00",
    "MO": "4.225", "MT": "0.00", "NE": "5.50", "NV": "6.85", "NH": "0.00", "NJ": "6.625",
    "NM": "4.875", "NY": "4.00", "NC": "4.75", "ND": "5.00", "OH": "5.75", "OK": "4.50",
    "OR": "0.00", "PA": "6.00", "RI": "7.00", "SC": "6.00", "SD": "4.20", "TN": "7.00",
    "TX": "6.25", "UT": "6.10", "VT": "6.00", "VA": "5.30", "WA": "6.50", "WV": "6.00",
    "WI": "5.00", "WY": "4.00", "DC": "6.00",
}
# END RATES

_CODES = {re.sub(r"[^a-z]", "", name.lower()): code for code, name in STATES.items()} | {"dc": "DC"}
_RATE = re.compile(r"^(\d{1,2}(?:\.\d{1,4})?)%$")


class _Tables(HTMLParser):
    """Every <table> on the page as (nearest preceding heading text, rows of cell texts)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[tuple[str, list[list[str]]]] = []
        self._heading, self._in_heading, self._last_heading = [], 0, ""
        self._rows, self._row, self._cell = None, None, None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4", "h5"):
            if not self._in_heading:
                self._heading = []
            self._in_heading += 1
        elif tag == "table":
            self._rows = []
        elif tag == "tr" and self._rows is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "h4", "h5") and self._in_heading:
            self._in_heading -= 1
            if not self._in_heading:
                self._last_heading = " ".join("".join(self._heading).split())
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._rows is not None:
            self.tables.append((self._last_heading, self._rows))
            self._rows = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        elif self._in_heading:
            self._heading.append(data)


def rates_in(html: str, heading: str = TABLE_HEADING) -> dict[str, str]:
    """{USPS code: printed percentage} from the table under `heading`. Raises ValueError unless the table is
    there and carries exactly the 50 states and DC, each with a well-formed percentage."""
    parser = _Tables()
    parser.feed(html)
    rows = next((rows for title, rows in parser.tables if title == heading), None)
    if rows is None:
        raise ValueError(f"no table headed {heading!r} on this page")
    head = rows[0] if rows else []
    if len(head) < 2 or head[0] != "State" or not re.fullmatch(r"State (Sales )?Tax Rate", head[1]):
        raise ValueError("the table's first two columns are not State and the state rate")
    out: dict[str, str] = {}
    for row in rows[1:]:
        name = re.sub(r"\([a-z]\)", "", row[0])
        code = _CODES.get(re.sub(r"[^a-z]", "", name.lower()))
        rate = _RATE.match(row[1].strip()) if len(row) > 1 else None
        if code is None or rate is None or code in out:
            raise ValueError(f"unexpected row {row[:2]!r}")
        out[code] = rate.group(1)
    if set(out) != set(STATES):
        raise ValueError("the table does not list exactly the 50 states and DC")
    return out


def check(path: str) -> int:
    """Compare RATES with the table on a saved copy of the source page. Prints every difference; 0 when none."""
    with open(path, encoding="utf-8") as handle:
        found = rates_in(handle.read())
    differing = sorted(code for code in STATES if found[code] != RATES.get(code))
    for code in differing:
        print(f"{code}: page {found[code]}%  table {RATES.get(code)}%")
    print(f"{len(STATES) - len(differing)} of {len(STATES)} rates match the page table {TABLE_HEADING!r}")
    return 1 if differing else 0
