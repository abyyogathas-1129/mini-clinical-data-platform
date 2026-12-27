"""Step 2: apply the rules in rules.py. raw_* tables in, clean_* tables out.

Each row is judged once and gets at most one reason to be left out. The reason is
written to the `issues` table with the row number and the *shape* of the bad value
("9999-99-99"), never the value itself, because the value may identify someone.
"""

from pathlib import Path

import duckdb

from .drugs import generic_names
from .ingest import COLUMNS
from .rules import MIN_PATIENTS

_REFERENCE = Path(__file__).parent / "reference"

_MACROS = r"""
-- The calendar date as written: no time zone conversion, which could move it by a day.
CREATE MACRO as_date(text) AS CASE
    WHEN regexp_full_match(text, '\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?')
    THEN try_cast(left(text, 10) AS DATE) END;
CREATE MACRO past_date(text) AS CASE WHEN as_date(text) <= current_date THEN as_date(text) END;
CREATE MACRO shape(text) AS
    regexp_replace(regexp_replace(left(text, 24), '\p{N}', '9', 'g'), '\p{L}', 'a', 'g');
CREATE MACRO is_code(text) AS regexp_full_match(text, '\d{1,18}(-\d)?|[A-Z]{2,6}');
CREATE MACRO age_on(birth, day) AS CASE WHEN birth IS NOT NULL THEN
    year(day) - year(birth) - CASE WHEN strftime(day, '%m%d') < strftime(birth, '%m%d') THEN 1 ELSE 0 END END;
CREATE MACRO same_unit(unit) AS CASE unit
    WHEN '[iU]/L' THEN 'U/L' WHEN 'K/uL' THEN '10*3/uL' WHEN 'ng/dl' THEN 'ng/dL' ELSE unit END;
"""


def clean(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(_MACROS)
    con.execute("CREATE TABLE changes (file VARCHAR, rule VARCHAR, rows BIGINT)")
    _clean_patients(con)
    _clean_conditions(con)
    _clean_medications(con)
    _clean_observations(con)


# --- helpers -----------------------------------------------------------------

def _repeat_number(table: str) -> str:
    columns = ", ".join(f'"{column}"' for column in COLUMNS[table])
    return f"row_number() OVER (PARTITION BY {columns} ORDER BY row_in_file)"


def _log_left_out(con, table: str) -> None:
    """Record every judged row that has a reason to be left out."""
    con.execute(f"""INSERT INTO issues
        SELECT '{table}', row_in_file, CASE reason WHEN 'repeated_row' THEN 'removed' ELSE 'rejected' END,
               reason, field, shape(bad_value)
        FROM judged_{table} WHERE reason IS NOT NULL""")


def _log_blanked(con, table: str, rule: str, field: str, value: str, where: str, source: str) -> None:
    con.execute(f"""INSERT INTO issues
        SELECT '{table}', row_in_file, 'blanked', '{rule}', '{field}', shape({value}) FROM {source} WHERE {where}""")


def _count(con, table: str, rule: str, query: str) -> None:
    con.execute(f"INSERT INTO changes SELECT '{table}', '{rule}', ({query})")


def _count_blanks(con, table: str, columns: list[str]) -> None:
    blanks = " + ".join(f'count(*) FILTER ("{column}" IS NULL)' for column in columns)
    _count(con, table, "blank_optional_field", f"SELECT {blanks} FROM raw_{table}")


def _judge_events(con, table: str, date: str, extra_required: str = "", extra_columns: str = "",
                  extra_checks: str = "", extra_joins: str = "") -> None:
    """The checks that conditions, medications and observations share."""
    required = ["PATIENT", date, "CODE"] + ([extra_required] if extra_required else [])
    is_blank = " OR ".join(f'e."{column}" IS NULL' for column in required)
    first_blank = "CASE " + " ".join(f"WHEN e.\"{c}\" IS NULL THEN '{c}'" for c in required) + " END"
    con.execute(f"""CREATE TABLE judged_{table} AS
        WITH numbered AS (SELECT *, {_repeat_number(table)} AS repeat_number FROM raw_{table}),
        checked AS (
            SELECT e.*, past_date(e."{date}") AS event_date, p.birth_date, p.death_date, {extra_columns}
                CASE
                    WHEN {is_blank} THEN {{rule: 'missing_required', field: {first_blank}, value: NULL}}
                    WHEN NOT is_code(e.CODE) THEN {{rule: 'bad_code', field: 'CODE', value: e.CODE}}
                    WHEN past_date(e."{date}") IS NULL
                        THEN {{rule: 'impossible_date', field: '{date}', value: e."{date}"}}
                    WHEN p.patient IS NULL THEN {{rule: 'unknown_patient', field: 'PATIENT', value: NULL}}
                    WHEN past_date(e."{date}") < p.birth_date
                        THEN {{rule: 'before_birth', field: '{date}', value: e."{date}"}}
                    {extra_checks}
                    WHEN e.repeat_number > 1 THEN {{rule: 'repeated_row', field: NULL, value: NULL}}
                END AS problem
            FROM numbered e LEFT JOIN clean_patients p ON p.patient = e.PATIENT {extra_joins})
        SELECT * EXCLUDE (problem), problem.rule AS reason, problem.field AS field, problem.value AS bad_value
        FROM checked""")
    _log_left_out(con, table)
    _count(con, table, "after_death",
           f"SELECT count(*) FROM judged_{table} WHERE reason IS NULL AND event_date > death_date")


def _judge_stop_dates(con, table: str) -> None:
    """Blank a stop date that cannot be right, but keep the row."""
    con.execute(f"""CREATE TABLE kept_{table} AS
        SELECT *, CASE WHEN past_date("STOP") >= event_date THEN past_date("STOP") END AS stop_date
        FROM judged_{table} WHERE reason IS NULL""")
    _log_blanked(con, table, "bad_stop_date", "STOP", '"STOP"',
                 '"STOP" IS NOT NULL AND stop_date IS NULL', f"kept_{table}")


# --- one function per file ---------------------------------------------------

def _clean_patients(con) -> None:
    con.execute(f"""CREATE TABLE judged_patients AS
        WITH numbered AS (SELECT *, {_repeat_number("patients")} AS repeat_number FROM raw_patients),
        counted AS (SELECT *, count(*) FILTER (repeat_number = 1) OVER (PARTITION BY Id) AS versions FROM numbered)
        SELECT *, CASE WHEN Id IS NULL THEN 'missing_required'
                       WHEN versions > 1 THEN 'conflicting_patient'
                       WHEN repeat_number > 1 THEN 'repeated_row' END AS reason,
               'Id' AS field, NULL::VARCHAR AS bad_value, past_date(BIRTHDATE) AS birth_date
        FROM counted""")
    _log_left_out(con, "patients")
    # Only expected values are copied for these fields, so stray text cannot leak through.
    con.execute("""CREATE TABLE clean_patients AS
        SELECT row_in_file, Id AS patient, birth_date, DEATHDATE,
               CASE WHEN birth_date IS NULL OR past_date(DEATHDATE) >= birth_date
                    THEN past_date(DEATHDATE) END AS death_date,
               CASE WHEN GENDER IN ('F', 'M') THEN GENDER END AS sex,
               CASE WHEN MARITAL IN ('M', 'S', 'D', 'W') THEN MARITAL END AS marital_status,
               CASE WHEN RACE IN ('white', 'black', 'asian', 'native', 'hawaiian', 'other') THEN RACE END AS race,
               CASE WHEN ETHNICITY IN ('hispanic', 'nonhispanic') THEN ETHNICITY END AS ethnicity,
               nullif(concat_ws('|', "FIRST", "LAST"), '') AS name,
               nullif(concat_ws('|', ADDRESS, CITY, ZIP), '') AS address,
               SSN AS ssn, DRIVERS AS driver, PASSPORT AS passport
        FROM judged_patients WHERE reason IS NULL""")
    _log_blanked(con, "patients", "bad_birth_or_death_date", "BIRTHDATE", "BIRTHDATE",
                 "reason IS NULL AND birth_date IS NULL", "judged_patients")
    _log_blanked(con, "patients", "bad_birth_or_death_date", "DEATHDATE", "DEATHDATE",
                 "DEATHDATE IS NOT NULL AND death_date IS NULL", "clean_patients")
    _count_blanks(con, "patients", ["DEATHDATE", "DRIVERS", "PASSPORT", "MARITAL"])


def _clean_conditions(con) -> None:
    _judge_events(con, "conditions", date="START")
    _judge_stop_dates(con, "conditions")
    con.execute("""CREATE TABLE clean_conditions AS
        SELECT PATIENT AS patient, ENCOUNTER AS encounter, event_date AS start_date, stop_date,
               age_on(birth_date, event_date) AS age_at_start, CODE AS code,
               mode(DESCRIPTION) OVER (PARTITION BY CODE) AS diagnosis
        FROM kept_conditions""")
    _count_blanks(con, "conditions", ["STOP", "ENCOUNTER"])


def _clean_medications(con) -> None:
    _judge_events(con, "medications", date="START", extra_required="DESCRIPTION")
    _judge_stop_dates(con, "medications")
    # One name per drug code, taken from the code's most common description.
    names = con.execute("SELECT CODE, mode(DESCRIPTION) FROM kept_medications GROUP BY CODE").fetchall()
    con.execute("CREATE TABLE drug_names (code VARCHAR, ingredients VARCHAR[])")
    con.execute("INSERT INTO drug_names SELECT unnest(?::VARCHAR[]), unnest(?::VARCHAR[][])",
                [[code for code, _ in names], [generic_names(text) for _, text in names]])
    con.execute("""CREATE TABLE clean_medications AS
        SELECT m.PATIENT AS patient, m.ENCOUNTER AS encounter, m.PAYER AS payer, m.event_date AS start_date,
               m.stop_date, age_on(m.birth_date, m.event_date) AS age_at_start, m.CODE AS code, d.ingredients,
               CASE WHEN is_code(m.REASONCODE) THEN m.REASONCODE END AS reason_code
        FROM kept_medications m JOIN drug_names d ON d.code = m.CODE""")
    _count(con, "medications", "generic_drug_name", """SELECT count(*) FROM kept_medications m
        JOIN drug_names d ON d.code = m.CODE WHERE m.DESCRIPTION <> array_to_string(d.ingredients, ' / ')""")
    _count(con, "medications", "time_removed", "SELECT count(*) FROM kept_medications WHERE length(\"START\") > 10")
    _count_blanks(con, "medications", ["STOP", "ENCOUNTER", "REASONCODE"])


def _clean_observations(con) -> None:
    _load_unit_tables(con)
    _judge_events(
        con, "observations", date="DATE", extra_required="VALUE",
        extra_columns="""n.number, s.unit AS standard_unit, c.factor, c."offset", c.rule AS unit_rule,""",
        extra_checks="""
            WHEN coalesce(e.TYPE, '') = 'text' THEN
                CASE WHEN e.repeat_number > 1 THEN {rule: 'repeated_row', field: NULL, value: NULL} END
            WHEN n.number IS NULL THEN {rule: 'not_a_number', field: 'VALUE', value: e.VALUE}
            WHEN c.rule IS NULL AND same_unit(e.UNITS) IS DISTINCT FROM s.unit AND NOT EXISTS (
                    SELECT 1 FROM conversions k WHERE k.code = e.CODE AND k.from_unit = same_unit(e.UNITS))
                THEN {rule: 'unknown_unit', field: 'UNITS', value: e.UNITS}
            WHEN c.rule IS NULL AND (same_unit(e.UNITS) IS DISTINCT FROM s.unit
                    OR n.number < s.low OR n.number > s.high)
                THEN {rule: 'impossible_value', field: 'VALUE', value: e.VALUE}""",
        extra_joins="""
            LEFT JOIN LATERAL (SELECT CASE WHEN isfinite(try_cast(e.VALUE AS DOUBLE))
                                           THEN try_cast(e.VALUE AS DOUBLE) END AS number) n ON true
            LEFT JOIN standard_units s ON s.code = e.CODE
            LEFT JOIN conversions c ON c.code = e.CODE AND c.from_unit = same_unit(e.UNITS)
                 AND n.number >= c.low AND n.number < c.high""")
    con.execute(f"""CREATE TABLE kept_observations AS
        SELECT *, TYPE = 'text' AS is_text,
               TYPE = 'text' AND shared_by < {MIN_PATIENTS} AS is_identifying
        FROM (SELECT o.*, t.shared_by FROM judged_observations o
              LEFT JOIN (SELECT CODE, VALUE, count(DISTINCT PATIENT) AS shared_by FROM judged_observations
                         WHERE reason IS NULL AND TYPE = 'text' GROUP BY CODE, VALUE) t
              ON t.CODE = o.CODE AND t.VALUE = o.VALUE AND o.TYPE = 'text'
              WHERE o.reason IS NULL)""")
    _log_blanked(con, "observations", "identifying_text", "VALUE", "VALUE", "is_identifying", "kept_observations")
    con.execute("""CREATE TABLE clean_observations AS
        SELECT PATIENT AS patient, ENCOUNTER AS encounter, event_date AS date,
               age_on(birth_date, event_date) AS age, CODE AS code,
               mode(DESCRIPTION) OVER (PARTITION BY CODE) AS test,
               CASE WHEN NOT is_text THEN round(number * coalesce(factor, 1) + coalesce("offset", 0), 4) END AS value,
               CASE WHEN NOT is_text THEN standard_unit END AS unit,
               CASE WHEN is_text AND NOT is_identifying THEN VALUE END AS text_value
        FROM kept_observations""")
    for rule in ("wrong_unit_label", "unit_converted"):
        _count(con, "observations", rule, f"SELECT count(*) FROM kept_observations WHERE unit_rule = '{rule}'")
    _count(con, "observations", "unit_spelling", """SELECT count(*) FROM kept_observations
        WHERE NOT is_text AND (unit_rule = 'unit_spelling' OR UNITS <> same_unit(UNITS))""")
    _count(con, "observations", "time_removed", 'SELECT count(*) FROM kept_observations WHERE length("DATE") > 10')
    _count(con, "observations", "same_time_different_result", """SELECT coalesce(sum(n), 0) FROM (
        SELECT count(*) AS n FROM kept_observations WHERE NOT is_text
        GROUP BY PATIENT, "DATE", CODE HAVING count(DISTINCT VALUE) > 1)""")
    _count_blanks(con, "observations", ["ENCOUNTER", "UNITS"])


def _load_unit_tables(con) -> None:
    con.execute("CREATE TABLE conversions AS SELECT * FROM read_csv(?, types = {'code': 'VARCHAR'})",
                [str(_REFERENCE / "unit_conversions.csv")])
    con.execute("""CREATE TABLE standard_units AS
        SELECT code, unit, low, high FROM read_csv(?, types = {'code': 'VARCHAR', 'low': 'DOUBLE', 'high': 'DOUBLE'})""",
                [str(_REFERENCE / "lab_units.csv")])
    # A test we have never seen: its most common unit in this folder becomes the standard.
    con.execute("""INSERT INTO standard_units
        SELECT CODE, mode(same_unit(UNITS)), NULL, NULL FROM raw_observations
        WHERE TYPE = 'numeric' AND CODE IS NOT NULL AND CODE NOT IN (SELECT code FROM standard_units)
        GROUP BY CODE""")
