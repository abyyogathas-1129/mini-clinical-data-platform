# Mini Clinical Data Platform

Turns four raw patient files into one clean, private dataset, then answers questions with counts, never records.

> **How many adults with type 2 diabetes had an HbA1c above 5.7% after starting metformin?**
> **66**, worked out by the pipeline and again, separately, from the raw files.

## Set up

You need Python 3.12 or newer. Download the hackathon data and unzip it anywhere outside this repository.

```
python -m venv .venv
.venv\Scripts\activate          (Windows)
source .venv/bin/activate       (Mac or Linux)
pip install -r requirements.txt
```

## Run

One command builds the dataset, checks it for leaks and answers the question (about 40 seconds):

```
python -m clinical_platform run --data path/to/coherent-clinical-data-csv
```

It works on any folder with the same four files. Results go to `output/`:

| File | What it is |
|---|---|
| `clinical.duckdb` | The clean, private dataset |
| `report.md` | Every rule, why it exists and how many rows it affected |
| `rejects.csv` | Every row rejected, removed or partly blanked, with the reason |

The first run also creates `.clinical-key`. It keeps the made-up IDs stable between runs. Keep it secret: with the
original data, it can link made-up IDs back to people.

## More commands

```
python -m clinical_platform break --data path/to/folder            attack it with 14 bad rows and 4 bad questions
python -m clinical_platform ask questions/metformin_hba1c.json     answer any question written as JSON
python -m clinical_platform counts diagnosis                       patients per diagnosis (or drug, or lab)
python -m clinical_platform serve                                  web API, with a try-it page at /docs
python -m pytest                                                   62 tests, on invented patients
```

## Asking a new question

No code is needed. `start` is the event that starts the clock. Everything else is optional.

```json
{
  "start": { "drug": "metformin" },
  "age_at_start": { "min": 18 },
  "sex": "F",
  "all_of": [
    { "diagnosis": "44054006" },
    { "lab": "4548-4", "op": ">", "value": 5.7, "when": "after", "within_days": 365 }
  ],
  "none_of": [ { "drug": "insulin lispro" } ]
}
```

`when` can be `any`, `before`, `on_or_before`, `after` or `on_or_after`. Fewer than 10 patients, including zero, is always refused.

## Where things are

| File in `clinical_platform/` | Job |
|---|---|
| `ingest.py` | Load the four files, and record lines that cannot be read |
| `clean.py`, `rules.py`, `drugs.py`, `reference/` | Apply the data rules; units and brand names are plain CSV files |
| `privacy.py` | Made-up IDs and date shifting |
| `leakcheck.py` | Search our own output for anything identifying |
| `query.py`, `api.py` | Answer questions with counts |
| `doublecheck.py` | Work out the answer a second way |
| `badinputs.py` | The bad input tests |
| `pipeline.py`, `__main__.py` | Run the steps in order; the command line |

The design, its limits and the AI log are in [DESIGN.md](DESIGN.md), also as a [one-page PDF](DESIGN.pdf).

Data: Coherent Data Set, MITRE, CC BY 4.0. All patients are synthetic. No data is included in this repository.
