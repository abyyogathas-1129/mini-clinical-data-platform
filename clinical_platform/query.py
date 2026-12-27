"""Step 4: count patients without showing any record.

A question is a small JSON object made only of diagnoses, drugs, lab results, sex and age.
There is no way to ask for a patient, a row or a date, and small counts are refused.
"""

from pathlib import Path
from typing import Literal

import duckdb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .rules import MIN_PATIENTS

REFUSAL = (f"Refused: fewer than {MIN_PATIENTS} patients match, and a small group could reveal who they are. "
           "Try a broader question.")

_COMPARE = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "=": "="}
_TIMING = {"before": "<", "on_or_before": "<=", "after": ">", "on_or_after": ">="}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unknown field, such as patient_id, is an error


class Event(_Strict):
    """One thing that happened to a patient: a diagnosis, a drug or a lab result."""
    diagnosis: str | None = Field(None, description="SNOMED code", examples=["44054006"])
    drug: str | None = Field(None, description="Generic ingredient", examples=["metformin"])
    lab: str | None = Field(None, description="LOINC code", examples=["4548-4"])
    op: Literal[">", ">=", "<", "<=", "="] | None = None
    value: float | None = None

    @model_validator(mode="after")
    def _one_kind(self):
        if sum(x is not None for x in (self.diagnosis, self.drug, self.lab)) != 1:
            raise ValueError("give exactly one of: diagnosis, drug, lab")
        if (self.op is None) != (self.value is None):
            raise ValueError("op and value go together")
        if self.op and not self.lab:
            raise ValueError("op and value only apply to a lab")
        return self


class Condition(Event):
    """An event, optionally timed against the start event."""
    when: Literal["any", "before", "on_or_before", "after", "on_or_after"] = "any"
    within_days: int | None = Field(None, ge=0, description="At most this many days from the start event")


class Ages(_Strict):
    min: int | None = Field(None, ge=0, le=89)
    max: int | None = Field(None, ge=0, le=89)


class Question(_Strict):
    """start = the event that starts the clock (its earliest date is used for each patient)."""
    start: Event | None = None
    age_at_start: Ages | None = None
    sex: Literal["F", "M"] | None = None
    all_of: list[Condition] = Field(default_factory=list, max_length=10)
    none_of: list[Condition] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _needs_start(self):
        timed = any(c.when != "any" or c.within_days is not None for c in self.all_of + self.none_of)
        if self.start is None and (timed or self.age_at_start):
            raise ValueError("age_at_start, when and within_days need a start event")
        return self


class Answer(BaseModel):
    answered: bool
    patients: int | None = None
    message: str


class Store:
    """Read-only access to the private dataset. Every public method returns counts, never rows."""

    def __init__(self, path: Path):
        if not Path(path).is_file():
            raise FileNotFoundError(f"No dataset at {path}. Run the pipeline first.")
        self._con = duckdb.connect(str(path), read_only=True)

    def close(self) -> None:
        self._con.close()

    def ask(self, question: Question) -> Answer:
        sql, params = _build(question)
        count = self._con.cursor().execute(sql, params).fetchone()[0]
        if count < MIN_PATIENTS:  # 0 gets the same reply as 9, so a refusal reveals nothing more
            return Answer(answered=False, message=REFUSAL)
        return Answer(answered=True, patients=count, message=f"{count:,} patients match.")

    def counts(self, kind: Literal["diagnosis", "drug", "lab"]) -> list[dict]:
        """Patients per diagnosis, drug or lab test. Groups that are too small are left out."""
        source = {
            "diagnosis": "SELECT patient_id, code, diagnosis AS name FROM conditions",
            "drug": "SELECT patient_id, name AS code, name FROM (SELECT patient_id, unnest(ingredients) AS name FROM medications)",
            "lab": "SELECT patient_id, code, test AS name FROM observations",
        }[kind]
        rows = self._con.cursor().execute(
            f"""SELECT code, any_value(name), count(DISTINCT patient_id) AS patients FROM ({source})
                GROUP BY code HAVING patients >= ? ORDER BY patients DESC, code""", [MIN_PATIENTS]).fetchall()
        return [{"code": code, "name": name, "patients": patients} for code, name, patients in rows]


def _build(question: Question) -> tuple[str, list]:
    """Turn a question into SQL. User input only ever travels as a bound parameter."""
    params: list = []
    where = ["true"]
    source = "patients p"
    if question.start:
        events, values = _events(question.start)
        params += values
        source += f""" JOIN (SELECT patient_id, min(date) AS date, arg_min(age, date) AS age
                             FROM ({events}) GROUP BY patient_id) start USING (patient_id)"""
    if question.sex:
        where.append("p.sex = ?")
        params.append(question.sex)
    if question.age_at_start and question.age_at_start.min is not None:
        where.append("start.age >= ?")
        params.append(question.age_at_start.min)
    if question.age_at_start and question.age_at_start.max is not None:
        where.append("start.age <= ?")
        params.append(question.age_at_start.max)
    for conditions, wanted in ((question.all_of, "EXISTS"), (question.none_of, "NOT EXISTS")):
        for condition in conditions:
            events, values = _events(condition)
            timing = ""
            if condition.when != "any":
                timing += f" AND e.date {_TIMING[condition.when]} start.date"
            if condition.within_days is not None:
                timing += " AND abs(e.date - start.date) <= ?"
                values = values + [condition.within_days]
            where.append(f"{wanted} (SELECT 1 FROM ({events}) e WHERE e.patient_id = p.patient_id{timing})")
            params += values
    return f"SELECT count(*) FROM {source} WHERE {' AND '.join(where)}", params


def _events(event: Event) -> tuple[str, list]:
    if event.diagnosis is not None:
        return "SELECT patient_id, start_date AS date, age_at_start AS age FROM conditions WHERE code = ?", [event.diagnosis]
    if event.drug is not None:
        return ("SELECT patient_id, start_date AS date, age_at_start AS age FROM medications "
                "WHERE list_contains(ingredients, ?)", [event.drug.strip().lower()])
    sql, params = "SELECT patient_id, date, age FROM observations WHERE code = ?", [event.lab]
    if event.op:
        sql += f" AND value {_COMPARE[event.op]} ?"
        params.append(event.value)
    return sql, params
