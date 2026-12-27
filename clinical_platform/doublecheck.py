"""Work out the research answer a second time, straight from the raw files.

This shares no code with the pipeline on purpose: no DuckDB, no cleaning step, no made-up IDs,
no shifted dates. If both ways agree, a bug would have to exist twice, in two different forms.
"""

import csv
from datetime import date
from pathlib import Path

DIABETES, HBA1C, HBA1C_LIMIT, ADULT = "44054006", "4548-4", 5.7, 18


def _rows(path: Path):
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        yield from csv.DictReader(handle)


def _day(text: str | None) -> date | None:
    try:
        day = date.fromisoformat((text or "").strip()[:10])
    except ValueError:
        return None
    return day if day <= date.today() else None


def answer_from_raw_files(folder: Path) -> int:
    born = {row["Id"]: _day(row["BIRTHDATE"]) for row in _rows(folder / "patients.csv")}
    diabetic = {row["PATIENT"] for row in _rows(folder / "conditions.csv") if row["CODE"] == DIABETES}

    started: dict[str, date] = {}
    for row in _rows(folder / "medications.csv"):
        if "metformin" in (row["DESCRIPTION"] or "").lower():
            day, patient = _day(row["START"]), row["PATIENT"]
            if day and (patient not in started or day < started[patient]):
                started[patient] = day

    def is_adult(patient: str) -> bool:
        birth, start = born.get(patient), started[patient]
        if birth is None:
            return False
        had_birthday = (start.month, start.day) >= (birth.month, birth.day)
        return start.year - birth.year - (0 if had_birthday else 1) >= ADULT

    group = {patient for patient in started if patient in diabetic and is_adult(patient)}
    high: set[str] = set()
    for row in _rows(folder / "observations.csv"):
        if row["CODE"] == HBA1C and row["PATIENT"] in group and row["UNITS"] == "%":
            day = _day(row["DATE"])
            try:
                value = float(row["VALUE"])
            except (TypeError, ValueError):
                continue
            if day and day > started[row["PATIENT"]] and HBA1C_LIMIT < value <= 20:
                high.add(row["PATIENT"])
    return len(high)
