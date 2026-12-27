"""Step 1: load the four CSV files as plain text, exactly as written."""

import csv
from pathlib import Path

import duckdb

# Only these columns are ever read. An unexpected extra column (say, "Email")
# therefore cannot slip through into the clean dataset.
COLUMNS = {
    "patients": ["Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST",
                 "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS",
                 "CITY", "STATE", "COUNTY", "ZIP", "LAT", "LON"],
    "conditions": ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
    "medications": ["START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST",
                    "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"],
    "observations": ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
}


class InputError(Exception):
    """The data folder cannot be used at all, with a message a person can act on."""


def load(con: duckdb.DuckDBPyConnection, folder: Path) -> dict[str, int]:
    """Create raw_<table> for each file. Returns the number of data rows in each file."""
    con.execute("""CREATE TABLE issues (
        file VARCHAR, row_in_file BIGINT, action VARCHAR, rule VARCHAR, field VARCHAR, shape VARCHAR)""")
    for table in COLUMNS:
        _check_header(folder / f"{table}.csv", COLUMNS[table])
    return {table: _load_file(con, folder / f"{table}.csv", table) for table in COLUMNS}


def _check_header(path: Path, needed: list[str]) -> None:
    if not path.is_file():
        raise InputError(f"Missing file: {path.name} was not found in {path.parent}")
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        header = next(csv.reader(handle), [])
    missing = [column for column in needed if column not in header]
    if missing:
        raise InputError(f"{path.name} is missing these columns: {', '.join(missing)}")


def _load_file(con: duckdb.DuckDBPyConnection, path: Path, table: str) -> int:
    # Spaces are trimmed and empty text becomes NULL, so "blank" means one thing everywhere.
    columns = ", ".join(f'nullif(trim("{column}"), \'\') AS "{column}"' for column in COLUMNS[table])
    con.execute(
        f"""CREATE TABLE raw_{table} AS
            SELECT row_number() OVER () AS good_row, {columns}
            FROM read_csv(?, header = true, all_varchar = true, delim = ',', quote = '"', escape = '"',
                          store_rejects = true, rejects_table = 'broken_{table}',
                          rejects_scan = 'scan_{table}', rejects_limit = 0)""",
        [str(path)],
    )
    con.execute(f"""INSERT INTO issues
        SELECT '{table}', line, 'rejected', 'broken_row', NULL, NULL
        FROM (SELECT DISTINCT line FROM broken_{table})""")

    # Broken rows are skipped by the reader, so add them back when numbering the rows after them.
    con.execute(f"""CREATE TABLE skipped AS
        SELECT line - 1 - row_number() OVER (ORDER BY line) AS good_rows_before,
               row_number() OVER (ORDER BY line) AS skipped_so_far
        FROM (SELECT DISTINCT line FROM broken_{table})""")
    con.execute(f"""CREATE OR REPLACE TABLE raw_{table} AS
        SELECT good_row + 1 + coalesce(skipped_so_far, 0) AS row_in_file, raw.* EXCLUDE (good_row)
        FROM raw_{table} raw ASOF LEFT JOIN skipped ON raw.good_row > skipped.good_rows_before""")
    con.execute("DROP TABLE skipped")
    good, broken = con.execute(f"""SELECT (SELECT count(*) FROM raw_{table}),
        (SELECT count(DISTINCT line) FROM broken_{table})""").fetchone()
    return good + broken
