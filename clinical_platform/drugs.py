"""Turn a prescription description into its generic ingredients.

"24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"  ->  ["metformin"]
"Yaz 28 Day Pack"  ->  ["drospirenone", "ethinyl estradiol"]
"""

import csv
import re
from pathlib import Path

_BRANDS_FILE = Path(__file__).parent / "reference" / "brands.csv"

_LEADING_SIZE = re.compile(r"^(abuse-deterrent\s+|nda\d+\s+)*([\d.]+\s*(ml|hr|actuat)\s+)*", re.I)
_BRACKETS = re.compile(r"\[.*?\]|\(.*?\)")
_STRENGTH_ONWARDS = re.compile(r"\s\d[\d.,/+]*\s*(mg|ml|mcg|unt|meq|%|day|actuat).*$", re.I)
_DOSE_FORM_ONWARDS = re.compile(r"\s(transdermal|oral|injection|injectable|topical|patch)\b.*$", re.I)
_SALTS = re.compile(
    r"\b(hydrochloride|hydrocholoride|hydrobromide|sodium|potassium|sulfate|acetate|maleate|succinate|"
    r"bitartrate|propionate|bromide|monohydrate|porcine|modified|macrocrystals)\b", re.I)
# Here the "salt" word is part of the drug's own name.
_KEEP_WHOLE = {"sodium chloride", "ferrous sulfate", "calcium carbonate"}


def _load_brands() -> dict[str, list[str]]:
    with _BRANDS_FILE.open(encoding="utf-8", newline="") as handle:
        return {row["brand"].lower(): row["ingredients"].split(" / ") for row in csv.DictReader(handle)}


BRANDS = _load_brands()


def generic_names(description: str) -> list[str]:
    """Return the sorted, lower-case generic ingredients of one prescription description."""
    text = _LEADING_SIZE.sub("", description.strip())
    names: set[str] = set()
    for part in re.split(r"\s*/\s+|(?<=[a-z])/(?=[A-Z])", _BRACKETS.sub("", text)):
        name = _clean(part)
        names.update(BRANDS.get(name, [name] if name else []))
    return sorted(names)


def _clean(part: str) -> str:
    name = _DOSE_FORM_ONWARDS.sub("", _STRENGTH_ONWARDS.sub("", " " + part))
    name = " ".join(name.lower().split())
    if name in _KEEP_WHOLE:
        return name
    return " ".join(_SALTS.sub("", name).split())
