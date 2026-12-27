"""Attack our own output: search everything we wrote for anything that identifies a patient.

The pipeline refuses to publish if this finds an original ID number, address or full name.
Two kinds of match are only a warning, because they are usually chance:
  - a single first or last name ("Brown" is a surname and a urine colour)
  - a short number where we print our own row numbers, totals or medical codes (patient 1042, row 1042)
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb

# Lower case with punctuation as spaces, so "999-10-1042" and "999 10 1042" are the same thing.
_MACROS = r"""CREATE MACRO plain(text) AS
    ' ' || trim(regexp_replace(lower(text), '[^\p{L}\p{N}]+', ' ', 'g')) || ' ';"""

_SECRETS = """
    CREATE TABLE secrets AS
    SELECT kind, plain(value) AS value, split_part(plain(value), ' ', 2) AS first_word FROM (
        SELECT DISTINCT kind, value FROM (
            UNPIVOT (SELECT Id AS "patient ID", SSN AS "SSN", replace(SSN, '-', '') AS "SSN ", DRIVERS AS "driver number", PASSPORT AS "passport number",
                            ADDRESS AS "address", LAT AS "latitude", LON AS "longitude",
                            "FIRST" || ' ' || "LAST" AS "full name", "FIRST" AS "name", "LAST" AS "name ",
                            MAIDEN AS "name  "
                     FROM raw_patients)
            ON COLUMNS(*) INTO NAME kind VALUE value))
    WHERE length(value) >= 4"""


@dataclass
class LeakReport:
    leaks: list[str]
    warnings: list[str]
    searched_for: int  # distinct original values
    searched_in: int   # distinct pieces of output


def check(con: duckdb.DuckDBPyConnection, store: Path, text_files: list[Path]) -> LeakReport:
    con.execute(_MACROS)
    con.execute(_SECRETS)
    con.execute("CREATE TABLE written (place VARCHAR, value VARCHAR)")
    con.execute(f"ATTACH '{str(store).replace(chr(39), chr(39) * 2)}' AS checked (READ_ONLY)")
    leaks = _check_made_up_ids(con) + _check_dates_moved(con)
    _collect_text(con, text_files)
    con.execute("DETACH checked")

    # Match on the first word (fast), then confirm the whole value is there.
    hits = con.execute(r"""
        WITH words AS (SELECT DISTINCT place, plain(value) AS value,
                              unnest(string_split(trim(plain(value)), ' ')) AS word FROM written)
        SELECT place, trim(kind),
               trim(kind) = 'name' OR (regexp_full_match(trim(s.value), '\d{1,8}')
                                       AND regexp_matches(place, '(code|\.csv|\.md)$')) AS may_be_chance,
               count(DISTINCT s.value)
        FROM words w
        JOIN secrets s ON s.first_word = w.word AND contains(w.value, s.value)
        GROUP BY ALL ORDER BY ALL""").fetchall()
    warnings = []
    for place, kind, may_be_chance, count in hits:
        (warnings if may_be_chance else leaks).append(f"{place} contains {count} original {kind} value(s)")
    searched_for, searched_in = con.execute(
        "SELECT (SELECT count(*) FROM secrets), (SELECT count(*) FROM written)").fetchone()
    return LeakReport(leaks, warnings, searched_for, searched_in)


def _text_columns(con) -> list[tuple[str, str]]:
    return con.execute("""SELECT table_name, column_name FROM duckdb_columns()
        WHERE database_name = 'checked' AND data_type LIKE 'VARCHAR%'""").fetchall()


def _check_made_up_ids(con) -> list[str]:
    leaks = []
    for table, column in _text_columns(con):
        if column.endswith("_id"):
            wrong = con.execute(f"""SELECT count(*) FROM checked.{table}
                WHERE NOT regexp_full_match({column}, '[A-Z]{{3}}-[0-9a-f]{{16}}')""").fetchone()[0]
            if wrong:
                leaks.append(f"{table}.{column} has {wrong} values that are not made-up IDs")
    return leaks


def _check_dates_moved(con) -> list[str]:
    unmoved = con.execute("""SELECT count(*) FROM checked.patients p
        JOIN made_up m ON m.kind = 'patient' AND m.id = p.patient_id
        JOIN clean_patients c ON c.patient = m.original WHERE p.birth_date = c.birth_date""").fetchone()[0]
    return [f"patients.birth_date has {unmoved} real birth dates"] if unmoved else []


def _collect_text(con, text_files: list[Path]) -> None:
    for table, column in _text_columns(con):
        if not column.endswith("_id"):
            con.execute(f"""INSERT INTO written SELECT DISTINCT '{table}.{column}', {column}::VARCHAR
                            FROM checked.{table} WHERE {column} IS NOT NULL""")
    for path in text_files:
        con.execute("INSERT INTO written SELECT ?, unnest(?::VARCHAR[])",
                    [path.name, path.read_text(encoding="utf-8").splitlines()])
