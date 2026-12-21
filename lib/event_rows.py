"""Turn an event attendee file (CSV, XLSX or JSON) into plain JSON rows for the event-ingest agent.

The agent used to parse the spreadsheet itself, which needed a general shell.
Parsing is mechanical, so it happens here and the agent gets rows it can read
with file tools: one object per row, keyed by the file's own column headers,
plus `_sheet` for workbooks (every sheet is read, not only the first).

  python3 lib/event_rows.py <input-file> [--out .agent-in/event-rows.json]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


def _clean(v) -> str:
    return "" if v is None else str(v).strip()


def _table(grid: list[list[str]]) -> list[dict]:
    """Rows as dicts. The header is the first row with at least two filled cells
    (exports often start with a banner line); a column with a blank header keeps
    its data under `column_<n>` so nothing is dropped before the agent sees it."""
    start = next((i for i, row in enumerate(grid) if sum(1 for c in row if c) >= 2), None)
    if start is None:  # a one-column list
        start = next((i for i, row in enumerate(grid) if any(row)), None)
    if start is None:
        return []
    headers = [h or f"column_{n + 1}" for n, h in enumerate(grid[start])]
    out = []
    for row in grid[start + 1:]:
        cells = row + [""] * (len(headers) - len(row))
        rec = {h: cells[n] for n, h in enumerate(headers)}
        for n in range(len(headers), len(cells)):
            if cells[n]:
                rec[f"column_{n + 1}"] = cells[n]
        if any(rec.values()):
            out.append(rec)
    return out


def rows_from_csv(path: Path) -> list[dict]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excel's default export on Windows
    return _table([[_clean(c) for c in row] for row in csv.reader(text.splitlines())])


def rows_from_xlsx(path: Path) -> list[dict]:
    import openpyxl  # only needed for workbooks

    out: list[dict] = []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        for row in _table([[_clean(c) for c in values] for values in ws.iter_rows(values_only=True)]):
            row["_sheet"] = ws.title
            out.append(row)
    return out


def load(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        rows = rows_from_csv(path)
    elif suffix in (".xlsx", ".xlsm"):
        rows = rows_from_xlsx(path)
    elif suffix == ".json":
        data = json.loads(path.read_text())
        rows = data if isinstance(data, list) else [data]
    else:
        raise ValueError(f"unsupported event file type: {path.suffix}")
    return [r for r in rows if isinstance(r, dict) and any(_clean(v) for v in r.values())]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("input")
    p.add_argument("--out", default=".agent-in/event-rows.json")
    args = p.parse_args(argv)
    src = Path(args.input)
    if not src.is_file():
        print(f"::error::event file not found: {src}")
        return 1
    rows = load(src)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    print(f"event-rows: {len(rows)} row(s) from {src.name}; columns: {sorted({k for r in rows for k in r})}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
