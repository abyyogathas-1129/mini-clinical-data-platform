"""Break our own pipeline on purpose.

Takes a small sample of the real folder, adds bad rows to it, and runs the full pipeline on both.
The bad rows are aimed at the research answer: most give a high HbA1c to a patient who should
not be counted, so any bad row that slipped through would change the answer.
"""

import csv
import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb
from pydantic import ValidationError

from .ingest import COLUMNS
from .pipeline import run
from .query import Question, Store

SAMPLE_PATIENTS = 200


@dataclass
class BadRow:
    title: str
    file: str
    values: dict | None      # None means a broken line, written as it is
    rule: str                # the rule that should catch it


@dataclass
class Outcome:
    title: str
    response: str
    passed: bool


def break_it(data: Path, question: Question) -> tuple[list[Outcome], list[Outcome]]:
    """Return what happened to each bad row and to each bad question."""
    with tempfile.TemporaryDirectory(prefix="clinical-break-") as temp:
        work = Path(temp)
        good, bad = work / "good", work / "bad"
        target = _make_sample(data, good, bad)
        rows = _bad_rows(target)
        positions = _append(bad, rows)
        key = work / "key"
        before, after = run(good, work / "out-good", key), run(bad, work / "out-bad", key)

        outcomes = _row_outcomes(rows, positions, before, after, work / "out-bad" / "rejects.csv")
        first, second = _ask(before.store, question), _ask(after.store, question)
        outcomes.append(Outcome("The research answer, with and without the bad rows",
                                f"{first} / {second}", first == second))
        return outcomes, _bad_questions(before.store)


def _ask(store_path: Path, question: Question) -> str:
    store = Store(store_path)
    try:
        answer = store.ask(question)
        return str(answer.patients) if answer.answered else "refused"
    finally:
        store.close()


# --- bad rows ----------------------------------------------------------------

def _make_sample(data: Path, good: Path, bad: Path) -> dict:
    """Copy some metformin patients into two folders, and pick a patient to aim the bad rows at."""
    con = duckdb.connect()
    for table in COLUMNS:
        con.execute(f"""CREATE VIEW {table} AS SELECT * FROM read_csv(?, header = true, all_varchar = true,
            delim = ',', quote = '"', escape = '"', ignore_errors = true)""".replace("?", _quoted(data / f"{table}.csv")))
    con.execute(f"""CREATE TABLE sample AS SELECT DISTINCT PATIENT FROM medications
        WHERE DESCRIPTION ILIKE '%metformin%' ORDER BY PATIENT LIMIT {SAMPLE_PATIENTS}""")
    for folder in (good, bad):
        folder.mkdir()
    for table in COLUMNS:
        column = "Id" if table == "patients" else "PATIENT"
        con.execute(f"CREATE TABLE s_{table} AS SELECT * FROM {table} WHERE {column} IN (FROM sample)")
        for folder in (good, bad):
            con.execute(f"COPY s_{table} TO {_quoted(folder / f'{table}.csv')} (HEADER, DELIMITER ',')")

    # Someone on metformin with no high HbA1c afterwards: they must stay uncounted.
    row = con.execute("""
        WITH started AS (SELECT PATIENT, min(left("START", 10)) AS day FROM s_medications
                         WHERE DESCRIPTION ILIKE '%metformin%' GROUP BY PATIENT)
        SELECT p.Id, p."FIRST" || ' ' || p."LAST", s.day,
               EXISTS (SELECT 1 FROM s_observations o WHERE o.PATIENT = p.Id AND o.CODE = '4548-4'
                       AND try_cast(o.VALUE AS DOUBLE) > 5.7 AND left(o.DATE, 10) > s.day) AS counted
        FROM started s JOIN s_patients p ON p.Id = s.PATIENT ORDER BY counted, p.Id LIMIT 1""").fetchone()
    if row is None:
        raise ValueError("This folder has no metformin patients to build the test from.")
    repeat = con.execute("SELECT * FROM s_observations LIMIT 1")
    names = [column[0] for column in repeat.description]
    return {"id": row[0], "name": row[1], "start": row[2], "existing_row": dict(zip(names, repeat.fetchone()))}


def _quoted(path: Path) -> str:
    return "'" + path.as_posix().replace("'", "''") + "'"


def _bad_rows(target: dict) -> list[BadRow]:
    later = f"{int(target['start'][:4]) + 1}-06-15T10:00:00Z"
    hba1c = {"DATE": later, "PATIENT": target["id"], "CODE": "4548-4", "DESCRIPTION": "Hemoglobin A1c",
             "VALUE": "9.1", "UNITS": "%", "TYPE": "numeric"}
    new_patient = {"Id": "test-duplicate-patient", "FIRST": "Test", "LAST": "Person", "GENDER": "F"}
    return [
        BadRow("HbA1c of 48 labelled % (it is really mmol/mol)", "observations", hba1c | {"VALUE": "48"}, "impossible_value"),
        # On the start day itself, so it is valid data that still must not be counted.
        BadRow("HbA1c of 48 correctly labelled mmol/mol", "observations",
               hba1c | {"VALUE": "48", "UNITS": "mmol/mol", "DATE": target["start"] + "T23:59:59Z"}, "unit_converted"),
        BadRow("HbA1c in a unit it is never measured in (mg/dL)", "observations", hba1c | {"UNITS": "mg/dL"}, "unknown_unit"),
        BadRow("HbA1c result that is not a number", "observations", hba1c | {"VALUE": "high"}, "not_a_number"),
        BadRow("Test on 30 February", "observations", hba1c | {"DATE": "2021-02-30T10:00:00Z"}, "impossible_date"),
        BadRow("Test in the year 2999", "observations", hba1c | {"DATE": "2999-01-01T10:00:00Z"}, "impossible_date"),
        BadRow("Test from before the patient was born", "observations", hba1c | {"DATE": "1800-01-01T10:00:00Z"}, "before_birth"),
        BadRow("Result for a patient who does not exist", "observations", hba1c | {"PATIENT": "nobody"}, "unknown_patient"),
        BadRow("Exact copy of an existing row", "observations", target["existing_row"], "repeated_row"),
        BadRow("Line cut off halfway", "observations", None, "broken_row"),
        BadRow("Patient's full name typed as a result", "observations",
               hba1c | {"CODE": "75325-1", "VALUE": target["name"], "UNITS": "", "TYPE": "text"}, "identifying_text"),
        BadRow("Patient's name typed as a diagnosis code", "conditions",
               {"START": later[:10], "PATIENT": target["id"], "CODE": target["name"], "DESCRIPTION": "x"}, "bad_code"),
        BadRow("Two people with the same patient ID (first)", "patients", new_patient | {"BIRTHDATE": "1950-01-01"}, "conflicting_patient"),
        BadRow("Two people with the same patient ID (second)", "patients", new_patient | {"BIRTHDATE": "1990-01-01"}, "conflicting_patient"),
    ]


def _append(folder: Path, rows: list[BadRow]) -> list[int]:
    """Add the bad rows to the files. Returns the row number each one landed on."""
    positions = []
    for row in rows:
        path = folder / f"{row.file}.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader)
            positions.append(2 + sum(1 for _ in reader))
        with path.open("a", encoding="utf-8", newline="") as handle:
            if row.values is None:
                handle.write("2021-01-01T10:00:00Z,cut-off\n")
            else:
                csv.DictWriter(handle, header, restval="", lineterminator="\n").writerow(row.values)
    return positions


def _row_outcomes(rows, positions, before, after, rejects: Path) -> list[Outcome]:
    with rejects.open(encoding="utf-8", newline="") as handle:
        caught = {(r["file"], int(r["row_in_file"])): (r["action"], r["rule"]) for r in csv.DictReader(handle)}
    outcomes = []
    for row, position in zip(rows, positions):
        action, rule = caught.get((row.file, position), ("kept", "no rule"))
        if row.rule == "unit_converted" and _total(after, row.rule) == _total(before, row.rule) + 1:
            action, rule = "fixed", row.rule
        outcomes.append(Outcome(row.title, f"{action}: {rule}", rule == row.rule))
    return outcomes


def _total(result, rule: str) -> int:
    return sum(r["rows"] for r in result.rules if r["rule"] == rule)


# --- bad questions -----------------------------------------------------------

def _bad_questions(store_path: Path) -> list[Outcome]:
    with duckdb.connect(str(store_path), read_only=True) as con:
        rare_code, age, sex = con.execute("""
            SELECT c.code, any_value(c.age_at_start), any_value(p.sex) FROM conditions c JOIN patients p USING (patient_id)
            WHERE c.age_at_start BETWEEN 0 AND 89
            GROUP BY c.code ORDER BY count(DISTINCT patient_id), c.code LIMIT 1""").fetchone()
    questions = [
        ("One person: exact age, sex and a rare diagnosis",
         {"start": {"diagnosis": rare_code}, "age_at_start": {"min": age, "max": age}, "sex": sex}),
        ("A diagnosis nobody has (must look the same as 1 to 9)", {"all_of": [{"diagnosis": "999999999"}]}),
        ("Asking for a patient by ID", {"patient_id": "PAT-0000000000000000"}),
        ("Hidden SQL inside a drug name", {"all_of": [{"drug": "x') OR 1=1 --"}]}),
    ]
    store, outcomes = Store(store_path), []
    try:
        for title, body in questions:
            try:
                answer = store.ask(Question.model_validate(body))
                outcomes.append(Outcome(title, answer.message, not answer.answered))
            except ValidationError as error:
                problem = error.errors()[0]
                outcomes.append(Outcome(title, f"Invalid question: {problem['loc'][0]} is not allowed", True))
    finally:
        store.close()
    return outcomes
