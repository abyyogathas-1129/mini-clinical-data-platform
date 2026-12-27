"""Run every step in order: load, clean, protect, check for leaks, report."""

import csv
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb

from . import clean, ingest, leakcheck, privacy
from .rules import RULES


class LeakFound(Exception):
    """The finished output contained something identifying, so it was not published."""


@dataclass
class Result:
    store: Path
    report: Path
    rows: list[dict]      # one per file: read, kept, rejected, removed
    rules: list[dict]     # one per rule and file: rows affected
    leak_report: leakcheck.LeakReport


def run(data: Path, out: Path, key_file: Path) -> Result:
    """Build the private dataset from `data`. Nothing appears in `out` unless every check passes."""
    if key_file.resolve().is_relative_to(out.resolve()):
        raise ingest.InputError("Keep the key file outside the output folder, or the made-up IDs can be undone.")
    key = privacy.load_or_create_key(key_file)
    out.mkdir(parents=True, exist_ok=True)
    # Raw data lives only in this in-memory database and a temporary folder that is always deleted.
    with tempfile.TemporaryDirectory(prefix="clinical-") as temp, duckdb.connect() as con:
        work = Path(temp)
        con.execute(f"SET temp_directory = '{(work / 'spill').as_posix()}'")
        read = ingest.load(con, data)
        clean.clean(con)
        privacy.protect(con, key, work / "clinical.duckdb")

        rows, rules = _row_totals(con, read), _rule_totals(con)
        _write_rejects(con, work / "rejects.csv")
        _write_report(rows, rules, work / "report.md")
        found = leakcheck.check(
            con, work / "clinical.duckdb", [work / "rejects.csv", work / "report.md"])
        if found.leaks:
            raise LeakFound("Nothing was published. Identifying details found:\n  " + "\n  ".join(found.leaks))
        for name in ("clinical.duckdb", "rejects.csv", "report.md"):
            shutil.copyfile(work / name, out / name)
    return Result(out / "clinical.duckdb", out / "report.md", rows, rules, found)


def _row_totals(con, read: dict[str, int]) -> list[dict]:
    totals = []
    for table, row_count in read.items():
        kept = con.execute(f"SELECT count(*) FROM clean_{table}").fetchone()[0]
        left_out = dict(con.execute("""SELECT action, count(*) FROM issues
            WHERE file = ? AND action IN ('rejected', 'removed') GROUP BY action""", [table]).fetchall())
        rejected, removed = left_out.get("rejected", 0), left_out.get("removed", 0)
        if row_count != kept + rejected + removed:
            raise RuntimeError(f"{table}: {row_count} rows read, but only {kept + rejected + removed} accounted for.")
        totals.append({"file": table, "read": row_count, "kept": kept, "rejected": rejected, "removed": removed})
    return totals


def _rule_totals(con) -> list[dict]:
    found = con.execute("""SELECT rule, file, sum(rows)::BIGINT FROM (
        SELECT rule, file, count(*) AS rows FROM issues GROUP BY rule, file
        UNION ALL SELECT rule, file, rows FROM changes) WHERE rows > 0 GROUP BY rule, file""").fetchall()
    order = {name: position for position, name in enumerate(RULES)}
    return [{"rule": rule, "action": RULES[rule].action, "file": file, "rows": count, "why": RULES[rule].why}
            for rule, file, count in sorted(found, key=lambda row: (order[row[0]], row[1]))]


def _write_rejects(con, path: Path) -> None:
    rows = con.execute("SELECT * FROM issues ORDER BY file, row_in_file, rule").fetchall()
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "row_in_file", "action", "rule", "field", "shape_of_value"])
        writer.writerows(rows)


def _write_report(rows: list[dict], rules: list[dict], path: Path) -> None:
    unused = [name for name in RULES if name not in {rule["rule"] for rule in rules}]
    lines = ["# Data quality report", "",
             "Every row is accounted for: read = kept + rejected + removed.", "",
             "| File | Read | Kept | Rejected | Removed as repeats |", "|---|---:|---:|---:|---:|"]
    lines += [f"| {r['file']}.csv | {r['read']:,} | {r['kept']:,} | {r['rejected']:,} | {r['removed']:,} |" for r in rows]
    lines += ["", "## What each rule did", "", "| Rule | What happens | File | Rows | Why |", "|---|---|---|---:|---|"]
    lines += [f"| {r['rule']} | {r['action']} | {r['file']} | {r['rows']:,} | {r['why']} |" for r in rules]
    lines += ["", "blank_optional_field counts blank fields, so one row can count more than once.", "",
              f"Rules that found nothing in this data: {', '.join(unused) or 'none'}.", "",
              "rejects.csv lists each rejected, removed or blanked row by its row number (the header is row 1).",
              "It shows only the shape of a bad value (9 for a digit, a for a letter), never the value.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
