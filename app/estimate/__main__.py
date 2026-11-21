"""python -m app.estimate rates <saved copy of the source page>

Checks the shipped state-rate table against a saved copy of the page it cites (see app/estimate/tax_table.py).
Reads the file only: no network, no model call.
"""
import sys

from app.estimate import tax_table


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "rates":
        print("usage: python -m app.estimate rates <saved copy of the source page>", file=sys.stderr)
        return 2
    try:
        return tax_table.check(argv[1])
    except (OSError, ValueError) as exc:
        print(f"could not check the table: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
