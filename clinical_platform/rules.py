"""Every data rule in one place: what it does and why.

action:
  rejected  the row is left out because we cannot trust it
  removed   the row is left out because it adds nothing (a repeat)
  blanked   the row is kept, but one bad or risky field is emptied
  fixed     the row is kept with a corrected value
  flagged   the row is kept unchanged and only counted
"""

from dataclasses import dataclass

# The smallest group we will ever describe. Counts below this are refused, and
# text shared by fewer patients than this is withheld.
MIN_PATIENTS = 10


@dataclass(frozen=True)
class Rule:
    name: str
    action: str
    why: str


_ALL = [
    # Rows we cannot trust
    Rule("broken_row", "rejected", "The row has the wrong number of columns or cannot be read, so its values may be in the wrong place."),
    Rule("missing_required", "rejected", "A row with no patient, date, code or result cannot answer any question."),
    Rule("bad_code", "rejected", "The code is not shaped like a medical code. It could even be a name typed in the wrong box."),
    Rule("impossible_date", "rejected", "The date does not exist, is in the future, or is not written as YYYY-MM-DD. We do not guess."),
    Rule("unknown_patient", "rejected", "The patient is not in patients.csv, so age and identity cannot be checked."),
    Rule("before_birth", "rejected", "The record is dated before the patient was born."),
    Rule("conflicting_patient", "rejected", "Two different rows claim the same patient ID. Choosing one would be a guess."),
    Rule("not_a_number", "rejected", "The result is marked numeric but is not a number."),
    Rule("unknown_unit", "rejected", "We have no safe conversion from this unit to the standard unit for this test."),
    Rule("impossible_value", "rejected", "The value is impossible in the unit given, so the unit or the value is wrong."),
    # Rows that add nothing
    Rule("repeated_row", "removed", "Every column matches an earlier row. The first copy is kept."),
    # Rows kept with one field emptied
    Rule("bad_birth_or_death_date", "blanked", "The date is impossible. The patient is kept, but is not counted when age is unknown."),
    Rule("bad_stop_date", "blanked", "The stop date is impossible or before the start. The start is still useful."),
    Rule("identifying_text", "blanked", "Fewer than 10 patients share this text (every ECG trace, for example), so it could point to one person."),
    # Rows kept with a corrected value
    Rule("wrong_unit_label", "fixed", "The number only makes sense in another unit, for the whole batch. The label or scale is corrected."),
    Rule("unit_converted", "fixed", "Converted to the standard unit for this test."),
    Rule("unit_spelling", "fixed", "Same unit written another way (K/uL and 10*3/uL)."),
    Rule("time_removed", "fixed", "Full timestamps become plain dates, as written. The clock time also identifies people (see DESIGN.md)."),
    Rule("generic_drug_name", "fixed", "Strengths, dose forms, salts and brand names become the generic ingredient."),
    # Rows kept as they are
    Rule("same_time_different_result", "flagged", "Same patient, test and time but a different result. Both are kept because neither is provably wrong."),
    Rule("after_death", "flagged", "Dated after death. Kept, because death certificates and late paperwork are normal."),
    Rule("blank_optional_field", "flagged", "An optional field is blank (stop date, encounter, reason). It stays blank; nothing is filled in."),
]

RULES = {rule.name: rule for rule in _ALL}
