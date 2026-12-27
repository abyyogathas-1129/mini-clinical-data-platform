# Design

**Final answer: 66 patients.** The pipeline processes the raw data in memory: it loads the files as text, cleans and de-identifies them, checks for privacy leaks, and saves only after every check has passed. Every row is accounted for: read = kept + rejected + removed.

## What I found in the data and how I handled it

- **Incorrect laboratory units:** 12,773 globulin results were labelled g/L, but values such as 2.7 only make sense in g/dL. Total protein had the opposite issue. I corrected only the batches listed in `unit_conversions.csv`. Other impossible values are rejected rather than guessed.
- **Time information could identify patients:** More than 1,500 patients had a usual time of day that was unique to them. Shifting dates would not hide that, so I kept only the dates.
- **Age calculations and date shifting:** 341 prescription ages would change if ages were calculated after shifting, because of leap years. I calculated the ages first.
- **ECG traces:** All 2,144 were unique, so text shared by fewer than 10 patients is not released.
- **Duplicates and missing values:** I removed 1,249 exact duplicates and kept rows that differ in any column. Blanks stay blank, but a row with no patient, date, code or result is rejected.

## Privacy and data protection

IDs are replaced with HMAC codes made with a secret key, so nobody can recreate them without it. All of a patient's dates move by the same 1 to 365 days, so the gaps between records stay the same. The rejection log shows only the format of a bad value, such as `9999-99-99`. Zero gets the same refusal as nine.

**Several queries together:** Asking for tests "after" starting metformin returns 66 patients, and "on or after" returns 70. Both are allowed, but subtracting them reveals information about just four patients. I would keep a query history for the whole project, because researchers may collaborate, and reject a query if its group differs from an earlier one by fewer than 10 patients. I would also round counts to the nearest five and limit queries.

## My additional feature: making the pipeline test itself

I wanted to answer one question: **how can I be confident that my own implementation is correct?** Before saving, the pipeline searches its output for 34,947 original values and blocks publishing if it finds an ID, address or full name. Separate code also calculates the answer independently, to catch a wrong result that raises no error.

## Limitations and what I left out

- The file is not fully anonymous: rare histories and ages over 89 remain. Researchers should use the API.
- The API has no user login and does not yet block the subtraction problem.
- Brand names and lab limits come from predefined lists, so a new brand keeps its name until it is added.
- I kept 172 cases of two different creatinine results at the same time. Nothing shows which is correct.
- I left out a dashboard to focus on data processing, validation and privacy checks.

## AI log

I used Claude Code to explore the dataset, write the pipeline and tests, and prepare this documentation.

| What the AI suggested or got wrong | What changed |
|---|---|
| Its first leak check could not finish within two minutes. | It now searches for matching words first. A full run takes about 40 seconds. |
| It planned to treat every patient name in the output as a leak. | Brown can also describe urine colour, so a single name is only a warning. |
| Its checks raised false alarms on other folders, such as patient ID 1042 matching row 1042. | Running three different test folders exposed this. Fixed, with new tests. |
| It considered coding a block for the subtraction problem. | Rejected. The brief asks for an explanation, and a partly tested block could refuse fair questions. |
