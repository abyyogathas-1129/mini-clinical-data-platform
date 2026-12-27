"""Work out the research answer a second time, straight from the raw files.

This shares no code with the pipeline on purpose: no DuckDB, no made-up IDs, no shifted dates.
It has its own short version of the rules for bad rows, so messy data does not cause a false alarm.
If both ways agree, a bug would have to exist twice, in two different forms.
"""

import csv
from datetime import date
from pathlib import Path

DIABETES, HBA1C, HBA1C_LIMIT, ADULT = "44054006", "4548-4", 5.7, 18
HBA1C_POSSIBLE = (2, 20)  # percent
METFORMIN = ("metformin", "glucophage", "fortamet", "glumetza", "janumet")


def _rows(path: Path):
    """Every readable row. A row with too many or too few columns is skipped."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            if None not in row and None not in row.values():
                yield row


def _day(text: str) -> date | None:
    try:
        day = date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None
    return day if day <= date.today() else None


def _birth_dates(path: Path) -> dict[str, date | None]:
    """Birth date per patient. An ID claimed by two different rows belongs to nobody."""
    versions: dict[str, set] = {}
    for row in _rows(path):
        versions.setdefault(row["Id"].strip(), set()).add(tuple(value.strip() for value in row.values()))
    return {row["Id"].strip(): _day(row["BIRTHDATE"]) for row in _rows(path) if len(versions[row["Id"].strip()]) == 1}


def _hba1c_percent(value: str, unit: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    if unit.strip() == "mmol/mol":
        number = number / 10.929 + 2.15  # the published IFCC to NGSP formula
    elif unit.strip() != "%":
        return None
    return number if HBA1C_POSSIBLE[0] <= number <= HBA1C_POSSIBLE[1] else None


def answer_from_raw_files(folder: Path) -> int:
    born = _birth_dates(folder / "patients.csv")

    def usable_day(patient: str, text: str) -> date | None:
        """The day of a record, if the patient is known and was alive to have it."""
        day = _day(text)
        if day is None or patient not in born or (born[patient] and day < born[patient]):
            return None
        return day

    diabetic = {row["PATIENT"].strip() for row in _rows(folder / "conditions.csv")
                if row["CODE"].strip() == DIABETES and usable_day(row["PATIENT"].strip(), row["START"])}

    started: dict[str, date] = {}
    for row in _rows(folder / "medications.csv"):
        if row["CODE"].strip() and any(name in row["DESCRIPTION"].lower() for name in METFORMIN):
            patient = row["PATIENT"].strip()
            day = usable_day(patient, row["START"])
            if day and (patient not in started or day < started[patient]):
                started[patient] = day

    def is_adult(patient: str) -> bool:
        birth, start = born[patient], started[patient]
        if birth is None:
            return False
        had_birthday = (start.month, start.day) >= (birth.month, birth.day)
        return start.year - birth.year - (0 if had_birthday else 1) >= ADULT

    group = {patient for patient in started if patient in diabetic and is_adult(patient)}
    high: set[str] = set()
    for row in _rows(folder / "observations.csv"):
        if row["CODE"].strip() == HBA1C and row["PATIENT"].strip() in group and row["TYPE"].strip() != "text":
            patient = row["PATIENT"].strip()
            day, percent = usable_day(patient, row["DATE"]), _hba1c_percent(row["VALUE"], row["UNITS"])
            if day and percent and day > started[patient] and percent > HBA1C_LIMIT:
                high.add(patient)
    return len(high)
