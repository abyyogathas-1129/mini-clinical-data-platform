"""A tiny invented hospital. Every person here is made up in this file."""

import csv
import json
from pathlib import Path

import pytest

from clinical_platform import pipeline
from clinical_platform.ingest import COLUMNS
from clinical_platform.query import Question, Store

QUESTION = json.loads((Path(__file__).parent.parent / "questions" / "metformin_hba1c.json").read_text())
METFORMIN = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"


class Hospital:
    """Collects rows, writes the four CSV files and runs the pipeline on them."""

    def __init__(self, folder: Path):
        self.folder, self.rows = folder, {table: [] for table in COLUMNS}
        self.data, self.key = folder / "data", folder / "secret" / "key"
        self.runs = 0

    def patient(self, pid, born="1960-05-05", **more):
        n = len(self.rows["patients"])
        self.rows["patients"].append({
            "Id": pid, "BIRTHDATE": born, "SSN": f"999-55-{n:04}", "DRIVERS": f"S9995{n:04}", "PASSPORT": f"X5{n:05}X",
            "FIRST": f"Firstname{n}", "LAST": f"Lastname{n}", "ADDRESS": f"{n} Invented Street", "CITY": "Boston",
            "ZIP": "02101", "LAT": f"42.{n:06}1", "LON": f"-71.{n:06}1", "GENDER": "F", "RACE": "white",
            "ETHNICITY": "nonhispanic", "MARITAL": "M"} | more)
        return pid

    def condition(self, pid, code="44054006", start="2010-01-01", **more):
        self.rows["conditions"].append({"START": start, "PATIENT": pid, "ENCOUNTER": f"enc-{pid}", "CODE": code,
                                        "DESCRIPTION": "Diabetes" if code == "44054006" else "Other"} | more)

    def drug(self, pid, start="2015-06-10T08:00:00Z", description=METFORMIN, code="860975", **more):
        self.rows["medications"].append({"START": start, "PATIENT": pid, "PAYER": "payer-1", "ENCOUNTER": f"enc-{pid}",
                                         "CODE": code, "DESCRIPTION": description} | more)

    def lab(self, pid, value="7.0", date="2016-01-01T09:00:00Z", code="4548-4", units="%", kind="numeric", **more):
        self.rows["observations"].append({"DATE": date, "PATIENT": pid, "ENCOUNTER": f"enc-{pid}", "CODE": code,
                                          "DESCRIPTION": f"Test {code}", "VALUE": value, "UNITS": units, "TYPE": kind} | more)

    def counted(self, pid, **patient):
        """A patient who should be counted by the research question."""
        self.patient(pid, **patient)
        self.condition(pid)
        self.drug(pid)
        self.lab(pid)

    def write(self):
        self.data.mkdir(exist_ok=True)
        for table, columns in COLUMNS.items():
            extra = sorted({key for row in self.rows[table] for key in row} - set(columns))
            with (self.data / f"{table}.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, columns + extra, restval="")
                writer.writeheader()
                writer.writerows(self.rows[table])
        return self.data

    def run(self, key=None):
        self.write()
        self.runs += 1
        return pipeline.run(self.data, self.folder / f"out{self.runs}", key or self.key)


@pytest.fixture
def hospital(tmp_path):
    """Twelve patients who should be counted: enough to be over the limit of 10."""
    hospital = Hospital(tmp_path)
    for number in range(12):
        hospital.counted(f"base-{number}")
    return hospital


def ask(result, question=QUESTION):
    store = Store(result.store)
    try:
        return store.ask(Question.model_validate(question))
    finally:
        store.close()


def rules(result):
    totals = {}
    for row in result.rules:
        totals[row["rule"]] = totals.get(row["rule"], 0) + row["rows"]
    return totals
