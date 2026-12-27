# Design

**Answer: 66 patients.** Raw files are loaded as text into memory, cleaned, made private, searched for leaks, and only
then saved. Raw data is never written to the output. Every row is accounted for: read = kept + rejected + removed.

## What I found in the data, and what I decided

- **Two labs have wrong units.** 12,773 globulin results say g/L, but values like 2.7 only make sense in g/dL. Trusting the
  label would make them ten times too small. Total protein has the opposite problem. I fix only batches listed in
  `unit_conversions.csv`. Any other impossible value is rejected, not guessed.
- **The clock time identifies people.** 1,522 patients have a usual time of day that no other patient shares. It would
  survive date shifting, so I keep dates only.
- **Date shifting can change ages.** Moving dates can push a birthday past a leap day. It would have changed 341
  prescription ages, so I work out ages before shifting.
- **ECG traces are like fingerprints.** All 2,144 are unique. Text shared by fewer than 10 patients is withheld.
- **Repeats:** 1,249 observation rows are exact copies and are removed. Rows that differ in any column are kept.
- **Blanks** stay blank. A row is rejected only if its patient, date, code or result is missing.

## Privacy

IDs become HMAC codes made with a secret key, so nobody can test a guess without it. Each patient's dates move by the same
1 to 365 days. Costs, birthplace and map location are left out. The reject log shows a bad value's shape
(`9999-99-99`), never the value. Questions can only be built from diagnoses, drugs, labs, sex and age. Zero gets the same
refusal as nine.

**Several questions can still reveal a few people.** Asking for tests "after" metformin gives 66, and "on or after" gives
70. Both are allowed, but subtracting them describes 4 people. To stop this I would log each researcher's
questions, compare every new group with groups already answered, and refuse if one sits inside the other with fewer than 10
people between them. Researchers can work together, so I would share that log across a project, round
counts to the nearest 5, and limit how many questions each project can ask.

## My own feature: the pipeline attacks and checks itself

Before saving, it searches its output for 31,415 original values and refuses to publish if it finds an ID, address or full
name. It also works out the answer again with separate code that shares nothing with the pipeline. The idea came from
asking "how would I know if I was wrong?" A privacy bug or a wrong count gives no error message.

## Limits and what I left out

- The dataset has no direct identifiers, but it is not anonymous. A rare history could still be recognised, so
  researchers should use the API, not the file. Most records end in 2021, which also hints at how far dates moved.
- The API has no login, and does not yet block the subtraction trick above.
- Brand names and lab limits come from short lists. A new brand keeps its brand name until it is added.
- 172 cases of two different creatinine results at the same moment are kept, because I cannot tell which is right.
- I left out a dashboard to spend the time on correctness and privacy.

## AI log

**Used for:** I used Claude Code to explore the data, write the code and tests, and draft this page.

| What it got wrong, or suggested | What changed |
|---|---|
| The first leak check compared every original value with every output line and did not finish in two minutes. | It now looks up matching words first. The whole run takes about 40 seconds. |
| It planned to treat any patient name found in the output as a leak. | "Brown" is also a urine colour. A single name is now a warning; a full name, ID or address blocks publishing. |
| It considered coding a block for the subtraction trick. | Rejected. The brief asks for an explanation, and a half-tested block could refuse fair questions. |
| All tests passed first time, which proved little. | Six bugs were planted on purpose. The tests caught all six. |
