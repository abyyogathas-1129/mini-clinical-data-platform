"""The edges of the research question. Twelve patients always count; each case adds one more."""

import pytest

from clinical_platform.doublecheck import answer_from_raw_files
from conftest import ask

CASES = {
    "test the day after starting": (1, dict(lab=dict(date="2015-06-11T00:00:01Z"))),
    "test on the same day, later hour": (0, dict(lab=dict(date="2015-06-10T23:59:59Z"))),
    "test before starting": (0, dict(lab=dict(date="2015-06-09T08:00:00Z"))),
    "exactly 5.7 is not above 5.7": (0, dict(lab=dict(value="5.7"))),
    "5.8 is above 5.7": (1, dict(lab=dict(value="5.8"))),
    "18th birthday on the start day": (1, dict(patient=dict(born="1997-06-10"))),
    "one day before turning 18": (0, dict(patient=dict(born="1997-06-11"))),
    "born on 29 February, turned 18 long ago": (1, dict(patient=dict(born="1996-02-29"))),
    "prediabetes is not diabetes": (0, dict(condition=dict(code="15777000"))),
    "diagnosed after starting the drug": (1, dict(condition=dict(start="2020-01-01"))),
    "a different drug": (0, dict(drug=dict(description="lisinopril 10 MG Oral Tablet", code="314076"))),
    "a time zone does not move the date": (0, dict(lab=dict(date="2015-06-10T23:30:00-05:00"))),
}


@pytest.mark.parametrize("extra, parts", CASES.values(), ids=CASES.keys())
def test_edge(hospital, extra, parts):
    hospital.patient("edge", **parts.get("patient", {}))
    hospital.condition("edge", **parts.get("condition", {}))
    hospital.drug("edge", **parts.get("drug", {}))
    hospital.lab("edge", **parts.get("lab", {}))
    assert ask(hospital.run()).patients == 12 + extra
    assert answer_from_raw_files(hospital.data) == 12 + extra


def test_earliest_metformin_row_is_the_start(hospital):
    hospital.counted("two-courses")
    hospital.rows["observations"][-1]["DATE"] = "2016-01-01T09:00:00Z"
    hospital.drug("two-courses", start="2018-01-01T08:00:00Z")
    assert ask(hospital.run()).patients == 13


def test_a_patient_with_many_high_tests_counts_once(hospital):
    for day in range(1, 6):
        hospital.lab("base-0", date=f"2017-01-0{day}T09:00:00Z")
    assert ask(hospital.run()).patients == 12


def test_age_survives_date_shifting_for_every_key(hospital):
    """Shifting can move a birthday past a leap day, so ages must come from the real dates."""
    hospital.counted("just-18", born="1997-06-10")
    hospital.counted("almost-18", born="1997-06-11")
    for number in range(6):
        key = hospital.folder / f"key{number}"
        assert ask(hospital.run(key)).patients == 13


def test_both_ways_agree_on_messy_data(hospital):
    """The second way must not raise a false alarm when a folder has bad rows in it."""
    for name in ("messy-mmol", "messy-ghost-diagnosis", "messy-too-early", "messy-no-code", "messy-brand", "messy-text"):
        hospital.patient(name)
    hospital.condition("messy-mmol"), hospital.drug("messy-mmol"), hospital.lab("messy-mmol", "48", units="mmol/mol")    # 6.5%: counts
    hospital.condition("messy-brand"), hospital.lab("messy-brand")
    hospital.drug("messy-brand", description="Glucophage 500 MG Oral Tablet", code="861008")                 # counts
    hospital.condition("messy-ghost-diagnosis", start="2015-13-45"), hospital.drug("messy-ghost-diagnosis"), hospital.lab("messy-ghost-diagnosis")
    hospital.condition("messy-too-early"), hospital.drug("messy-too-early", start="1801-01-01T00:00:00Z"), hospital.lab("messy-too-early")
    hospital.condition("messy-no-code"), hospital.drug("messy-no-code", code=""), hospital.lab("messy-no-code")
    hospital.condition("messy-text"), hospital.drug("messy-text"), hospital.lab("messy-text", "9", kind="text")
    hospital.counted("messy-twice")
    hospital.patient("messy-twice", born="1990-01-01")
    assert ask(hospital.run()).patients == 14
    assert answer_from_raw_files(hospital.data) == 14
