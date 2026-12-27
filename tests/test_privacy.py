import duckdb
import pytest
from fastapi.testclient import TestClient

from clinical_platform import clean, pipeline, privacy
from clinical_platform.api import create_app
from clinical_platform.query import REFUSAL
from conftest import QUESTION, ask


def rows(result, sql):
    with duckdb.connect(str(result.store), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_no_original_value_in_any_output_file(hospital):
    hospital.rows["patients"][0] |= {"EMAIL": "someone@example.com"}   # a column we never asked for
    hospital.lab("base-0", "Firstname0 Lastname0", code="75325-1", units="", kind="text")
    hospital.lab("Firstname1 Lastname1", "9")                           # a name where an ID belongs
    result = hospital.run()
    everything = b"".join(path.read_bytes() for path in result.store.parent.iterdir()).decode("latin-1")
    everything += str([rows(result, f"FROM {t}") for t in ("patients", "conditions", "medications", "observations")])
    for original in ("base-", "Firstname", "Lastname", "Invented Street", "999-55-", "S9995", "X50", "enc-", "example.com"):
        assert original not in everything


def test_made_up_ids_are_stable_for_one_key_and_different_for_another(hospital):
    ids = [rows(hospital.run(key), "SELECT * FROM patients") for key in (None, None, hospital.folder / "other")]
    assert ids[0] == ids[1]
    assert not {row[0] for row in ids[0]} & {row[0] for row in ids[2]}


def test_dates_move_together_and_clock_times_are_gone(hospital):
    result = hospital.run()
    gaps = rows(result, """SELECT DISTINCT m.start_date - p.birth_date, o.date - m.start_date, c.start_date - p.birth_date
        FROM patients p JOIN medications m USING (patient_id) JOIN observations o USING (patient_id)
        JOIN conditions c USING (patient_id)""")
    assert len(gaps) == 1 and gaps[0][1] == 205                         # 10 June 2015 to 1 January 2016
    assert rows(result, "SELECT count(*) FROM patients WHERE birth_date = DATE '1960-05-05'") == [(0,)]
    types = rows(result, "SELECT DISTINCT data_type FROM duckdb_columns() WHERE column_name LIKE '%date'")
    assert types == [("DATE",)]


def test_shift_is_never_zero():
    shifts = {privacy.shift_days(b"k" * 32, str(number)) for number in range(20_000)}
    assert 0 not in shifts and min(shifts) == -365 and max(shifts) == 365


@pytest.mark.parametrize("column", ["ssn", "name", "address"])
def test_leak_check_stops_a_real_leak(hospital, monkeypatch, column):
    """Sabotage the cleaning step so it copies an identifier, and check nothing is published."""
    original = clean._clean_conditions

    def sabotaged(con):
        original(con)
        con.execute(f"""UPDATE clean_conditions SET diagnosis = replace(p.{column}, '|', ' ')
                        FROM clean_patients p WHERE p.patient = clean_conditions.patient""")
    monkeypatch.setattr(clean, "_clean_conditions", sabotaged)
    with pytest.raises(pipeline.LeakFound, match="conditions.diagnosis"):
        hospital.run()
    assert not list((hospital.folder / "out1").iterdir())


def test_key_may_not_sit_in_the_output_folder(hospital):
    with pytest.raises(Exception, match="outside the output folder"):
        hospital.run(hospital.folder / "out1" / "key")


def test_small_counts_and_zero_get_the_same_refusal(hospital):
    for number in range(9):
        hospital.condition(f"base-{number}", code="111")
    for number in range(10):
        hospital.condition(f"base-{number}", code="222")
    result = hospital.run()
    replies = {code: ask(result, {"all_of": [{"diagnosis": code}]}) for code in ("111", "222", "333")}
    assert replies["222"].patients == 10
    assert replies["111"] == replies["333"] and replies["111"].patients is None and replies["111"].message == REFUSAL


def test_api(hospital):
    for number in range(9):
        hospital.condition(f"base-{number}", code="111")
    client = TestClient(create_app(hospital.run().store))
    assert client.post("/count", json=QUESTION).json()["patients"] == 12
    assert client.post("/count", json={"patient_id": "PAT-1"}).status_code == 422
    assert client.post("/count", json={"all_of": [{"drug": "x') OR 1=1 --"}]}).json()["answered"] is False
    assert [row["code"] for row in client.get("/counts/diagnosis").json()] == ["44054006"]   # 111 is not listed
    assert client.get("/counts/patients").status_code == 422


def test_other_questions(hospital):
    hospital.patient("man", GENDER="M")
    hospital.drug("man")
    result = hospital.run()
    count = lambda **question: ask(result, question).patients
    assert count(all_of=[{"drug": "Metformin"}]) == 13
    assert count(sex="F") == 12
    assert count(start={"drug": "metformin"}, none_of=[{"diagnosis": "44054006"}]) is None      # only one person
    assert count(start={"drug": "metformin"}, all_of=[{"lab": "4548-4", "when": "after", "within_days": 205}]) == 12
    assert count(start={"drug": "metformin"}, all_of=[{"lab": "4548-4", "when": "after", "within_days": 204}]) is None
    assert count(start={"diagnosis": "44054006"}, age_at_start={"min": 49, "max": 49}) == 12


def test_a_patient_id_that_looks_like_a_row_number_does_not_stop_publishing(hospital):
    for row_number in range(1000, 1040):
        hospital.patient(str(row_number))
    for _ in range(1100):
        hospital.lab("1000")                                            # repeats, so rejects.csv lists rows 1000 to 1039
    result = hospital.run()
    assert result.leak_report.warnings and not result.leak_report.leaks


def test_an_ssn_without_dashes_used_as_a_code_is_a_leak(hospital):
    hospital.condition("base-0", code="999550000")
    with pytest.raises(pipeline.LeakFound, match="SSN"):
        hospital.run()
