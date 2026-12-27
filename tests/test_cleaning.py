import csv

import duckdb
import pytest

from clinical_platform.drugs import generic_names
from clinical_platform.ingest import InputError
from conftest import ask, rules


def values(result, code):
    with duckdb.connect(str(result.store), read_only=True) as con:
        return con.execute("SELECT value, unit FROM observations WHERE code = ? ORDER BY value", [code]).fetchall()


@pytest.mark.parametrize("code, value, units, expected", [
    ("10834-0", "2.7", "g/L", (2.7, "g/dL")),               # wrong label: 2.7 g/L is not possible
    ("10834-0", "27", "g/L", (2.7, "g/dL")),                # right label: a real conversion
    ("2885-2", "68.6", "g/dL", (6.86, "g/dL")),             # wrong label the other way round
    ("2885-2", "7.1", "g/dL", (7.1, "g/dL")),               # already correct: left alone
    ("4548-4", "48", "mmol/mol", (6.543, "%")),
    ("1742-6", "40", "[iU]/L", (40, "U/L")),
    ("6690-2", "5.8", "K/uL", (5.8, "10*3/uL")),
])
def test_one_unit_per_lab_test(hospital, code, value, units, expected):
    hospital.lab("base-0", value, code=code, units=units, date="2014-01-01T09:00:00Z")
    assert expected in values(hospital.run(), code)


@pytest.mark.parametrize("rule, change", [
    ("impossible_value", dict(value="48")), ("impossible_value", dict(value="-1")),
    ("unknown_unit", dict(units="mg/dL")), ("unknown_unit", dict(units="")),
    ("not_a_number", dict(value="high")), ("not_a_number", dict(value="nan")), ("not_a_number", dict(value="inf")),
    ("missing_required", dict(value=" ")), ("missing_required", dict(date="")),
    ("impossible_date", dict(date="2021-02-30T00:00:00Z")), ("impossible_date", dict(date="03/04/2021")),
    ("impossible_date", dict(date="2999-01-01")), ("before_birth", dict(date="1950-01-01T00:00:00Z")),
    ("bad_code", dict(code="Jane Doe")),
])
def test_bad_lab_rows_are_rejected_with_a_reason(hospital, rule, change):
    clean = hospital.run()
    hospital.lab("base-0", **change)
    result = hospital.run()
    assert rules(result).get(rule, 0) == rules(clean).get(rule, 0) + 1
    assert result.rows[3]["rejected"] == 1 and result.rows[3]["kept"] == clean.rows[3]["kept"]


def test_unknown_patient_repeats_and_conflicts(hospital):
    hospital.lab("nobody")
    hospital.rows["observations"].append(dict(hospital.rows["observations"][0]))
    hospital.patient("twice", born="1950-01-01")
    hospital.patient("twice", born="1990-01-01")
    found = rules(hospital.run())
    assert (found["unknown_patient"], found["repeated_row"], found["conflicting_patient"]) == (1, 1, 2)


def test_impossible_birth_date_keeps_the_patient_but_does_not_guess_an_age(hospital):
    hospital.counted("no-age", born="1960-13-45")
    result = hospital.run()
    assert result.rows[0]["kept"] == 13 and ask(result).patients == 12


def test_stop_before_start_blanks_only_the_stop_date(hospital):
    hospital.drug("base-0", start="2016-01-02T00:00:00Z", STOP="2016-01-01T00:00:00Z")
    result = hospital.run()
    assert rules(result)["bad_stop_date"] == 1 and result.rows[2]["rejected"] == 0


def test_broken_lines_are_numbered_correctly(hospital):
    """A line the reader skips must not throw off the row numbers after it."""
    hospital.write()
    path = hospital.data / "observations.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(3, "only,three,columns")                      # row 4
    lines.insert(7, lines[1].replace("7.0", "not-a-number"))   # row 8
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    from clinical_platform import pipeline
    pipeline.run(hospital.data, hospital.folder / "out", hospital.key)
    with (hospital.folder / "out" / "rejects.csv").open(encoding="utf-8", newline="") as handle:
        found = {(int(row["row_in_file"]), row["rule"]) for row in csv.DictReader(handle)}
    assert found == {(4, "broken_row"), (8, "not_a_number")}


def test_missing_file_and_missing_column_are_explained(hospital):
    hospital.write()
    (hospital.data / "conditions.csv").write_text("START,STOP\n")
    from clinical_platform import pipeline
    with pytest.raises(InputError, match="missing these columns: PATIENT"):
        pipeline.run(hospital.data, hospital.folder / "out", hospital.key)
    (hospital.data / "conditions.csv").unlink()
    with pytest.raises(InputError, match="Missing file: conditions.csv"):
        pipeline.run(hospital.data, hospital.folder / "out", hospital.key)


@pytest.mark.parametrize("description, expected", [
    ("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet", ["metformin"]),
    ("Janumet 50/500 MG Oral Tablet", ["metformin", "sitagliptin"]),
    ("Acetaminophen 325 MG / oxyCODONE Hydrochloride 5 MG Oral Tablet", ["acetaminophen", "oxycodone"]),
    ("NDA020503 200 ACTUAT Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler", ["albuterol"]),
    ("Yaz 28 Day Pack", ["drospirenone", "ethinyl estradiol"]),
    ("1 ML Epoetin Alfa 4000 UNT/ML Injection [Epogen]", ["epoetin alfa"]),
    ("Sodium Chloride 9 MG/ML Injectable Solution", ["sodium chloride"]),
])
def test_generic_drug_names(description, expected):
    assert generic_names(description) == expected
