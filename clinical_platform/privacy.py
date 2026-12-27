"""Step 3: swap every identifier for a stable made-up ID and shift every date.

Made-up IDs are HMAC-SHA256(secret key, value). The same key always gives the same ID,
but nobody can work backwards or test a guess without the key. A plain hash would not be
enough: there are few enough SSNs to try them all.
"""

import hashlib
import hmac
import secrets
from pathlib import Path

import duckdb

MAX_SHIFT_DAYS = 365

# kind of ID -> (where the originals are, prefix of the made-up ID)
_IDENTIFIERS = {
    "patient": ("SELECT patient FROM clean_patients", "PAT"),
    "name": ("SELECT name FROM clean_patients", "NAM"),
    "address": ("SELECT address FROM clean_patients", "ADR"),
    "ssn": ("SELECT ssn FROM clean_patients", "SSN"),
    "driver": ("SELECT driver FROM clean_patients", "DRV"),
    "passport": ("SELECT passport FROM clean_patients", "PPT"),
    "payer": ("SELECT payer FROM clean_medications", "PAY"),
    "encounter": ("""SELECT encounter FROM clean_conditions UNION SELECT encounter FROM clean_medications
                     UNION SELECT encounter FROM clean_observations""", "ENC"),
}


def load_or_create_key(path: Path) -> bytes:
    """The key is the only way to link made-up IDs to real ones, so it never goes in the output folder."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="ascii")
        path.chmod(0o600)
    key = path.read_text(encoding="ascii").strip()
    if len(key) < 32:
        raise ValueError(f"The key in {path} is too short. Delete the file to create a new one.")
    return key.encode()


def _digest(key: bytes, kind: str, value: str) -> bytes:
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).digest()


def made_up_id(key: bytes, kind: str, value: str) -> str:
    return f"{_IDENTIFIERS[kind][1]}-{_digest(key, kind, value).hex()[:16]}"


def shift_days(key: bytes, patient: str) -> int:
    """Between 1 and 365 days, earlier or later. Never 0, so no real date survives."""
    number = int.from_bytes(_digest(key, "shift", patient)[:8])
    size = number // 2 % MAX_SHIFT_DAYS + 1
    return size if number % 2 else -size


def protect(con: duckdb.DuckDBPyConnection, key: bytes, store: Path) -> None:
    """Write the private dataset to `store`. Originals and shifts stay in memory and are never saved."""
    con.execute("CREATE TABLE made_up (kind VARCHAR, original VARCHAR, id VARCHAR)")
    for kind, (query, _) in _IDENTIFIERS.items():
        originals = [row[0] for row in con.execute(f"SELECT DISTINCT * FROM ({query}) WHERE #1 IS NOT NULL").fetchall()]
        ids = [made_up_id(key, kind, original) for original in originals]
        if len(set(ids)) != len(ids):
            raise RuntimeError(f"Two different {kind} values got the same made-up ID.")
        con.execute("INSERT INTO made_up SELECT ?, unnest(?::VARCHAR[]), unnest(?::VARCHAR[])", [kind, originals, ids])

    patients = [row[0] for row in con.execute("SELECT patient FROM clean_patients").fetchall()]
    con.execute("CREATE TABLE shifts (patient VARCHAR, days INTEGER)")
    con.execute("INSERT INTO shifts SELECT unnest(?::VARCHAR[]), unnest(?::INTEGER[])",
                [patients, [shift_days(key, patient) for patient in patients]])

    con.execute(f"ATTACH '{str(store).replace(chr(39), chr(39) * 2)}' AS store")
    con.execute(_WRITE_STORE)
    con.execute("DETACH store")


def _swap(kind: str) -> str:
    return f"LEFT JOIN made_up {kind}_id ON {kind}_id.kind = '{kind}' AND {kind}_id.original = t.{kind}"


# Rows are sorted by made-up ID, so row order gives no clue about the original order.
# Ages were worked out from the real dates: shifting can move a birthday past a leap day.
_WRITE_STORE = f"""
CREATE TABLE store.patients AS
    SELECT patient_id.id AS patient_id, name_id.id AS name_id, address_id.id AS address_id, ssn_id.id AS ssn_id,
           driver_id.id AS driver_id, passport_id.id AS passport_id, t.sex, t.race, t.ethnicity, t.marital_status,
           t.birth_date + s.days AS birth_date, t.death_date + s.days AS death_date
    FROM clean_patients t JOIN shifts s USING (patient)
    {_swap("patient")} {_swap("name")} {_swap("address")} {_swap("ssn")} {_swap("driver")} {_swap("passport")}
    ORDER BY patient_id.id;
CREATE TABLE store.conditions AS
    SELECT patient_id.id AS patient_id, encounter_id.id AS encounter_id, t.start_date + s.days AS start_date,
           t.stop_date + s.days AS stop_date, t.age_at_start, t.code, t.diagnosis
    FROM clean_conditions t JOIN shifts s USING (patient) {_swap("patient")} {_swap("encounter")}
    ORDER BY patient_id.id, start_date, t.code;
CREATE TABLE store.medications AS
    SELECT patient_id.id AS patient_id, encounter_id.id AS encounter_id, payer_id.id AS payer_id,
           t.start_date + s.days AS start_date, t.stop_date + s.days AS stop_date, t.age_at_start, t.code,
           t.ingredients, t.reason_code
    FROM clean_medications t JOIN shifts s USING (patient) {_swap("patient")} {_swap("encounter")} {_swap("payer")}
    ORDER BY patient_id.id, start_date, t.code;
CREATE TABLE store.observations AS
    SELECT patient_id.id AS patient_id, encounter_id.id AS encounter_id, t.date + s.days AS date, t.age,
           t.code, t.test, t.value, t.unit, t.text_value
    FROM clean_observations t JOIN shifts s USING (patient) {_swap("patient")} {_swap("encounter")}
    ORDER BY patient_id.id, date, t.code;
"""
