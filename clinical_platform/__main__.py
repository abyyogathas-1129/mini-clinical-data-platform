"""Command line. Start with:  python -m clinical_platform run --data <folder>"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import ValidationError

from . import doublecheck
from .badinputs import break_it
from .ingest import InputError
from .pipeline import LeakFound, run
from .query import Question, Store
from .rules import MIN_PATIENTS

RESEARCH_QUESTION = Path(__file__).parent.parent / "questions" / "metformin_hba1c.json"


def main() -> int:
    args = _parse_args()
    try:
        return args.command(args)
    except (InputError, LeakFound, FileNotFoundError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
    except ValidationError as error:
        print("Invalid question:", file=sys.stderr)
        for problem in error.errors():
            print(f"  {'.'.join(map(str, problem['loc'])) or 'question'}: {problem['msg']}", file=sys.stderr)
    return 1


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="clinical_platform", description="Mini Clinical Data Platform")
    commands = parser.add_subparsers(required=True)

    def command(name, function, help_text, data=False, store=False):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(command=function)
        if data:
            sub.add_argument("--data", type=Path, required=True, help="folder with the four CSV files")
        if store:
            sub.add_argument("--store", type=Path, default=Path("output/clinical.duckdb"))
        return sub

    runner = command("run", _run, "build the private dataset and answer the research question", data=True)
    runner.add_argument("--out", type=Path, default=Path("output"))
    runner.add_argument("--key-file", type=Path, default=Path(".clinical-key"), help="created on first use; keep it secret")
    command("break", _break, "attack the pipeline with bad rows and bad questions", data=True)
    command("ask", _ask, "answer a question from a JSON file", store=True).add_argument("question", type=Path)
    command("counts", _counts, "patients per diagnosis, drug or lab test", store=True).add_argument(
        "kind", choices=["diagnosis", "drug", "lab"])
    command("serve", _serve, "start the web API", store=True).add_argument("--port", type=int, default=8000)
    return parser.parse_args()


def _read_question(path: Path) -> Question:
    return Question.model_validate_json(path.read_text(encoding="utf-8"))


def _run(args) -> int:
    print(f"Building the private dataset from {args.data} ...")
    with ThreadPoolExecutor() as pool:
        second_way = pool.submit(doublecheck.answer_from_raw_files, args.data)
        result = run(args.data, args.out, args.key_file)
        expected = second_way.result()

    print(f"\n{'File':<14}{'Read':>11}{'Kept':>11}{'Rejected':>10}{'Repeats':>10}")
    for row in result.rows:
        print(f"{row['file']:<14}{row['read']:>11,}{row['kept']:>11,}{row['rejected']:>10,}{row['removed']:>10,}")
    print(f"\n{'Rule':<28}{'What happens':<14}{'File':<14}{'Rows':>11}")
    for rule in result.rules:
        print(f"{rule['rule']:<28}{rule['action']:<14}{rule['file']:<14}{rule['rows']:>11,}")

    check = result.leak_report
    print(f"\nLeak check: searched {check.searched_in:,} pieces of output for {check.searched_for:,} original values. None found.")
    for warning in check.warnings:
        print(f"  Look at this: {warning}. It is probably an ordinary word or number.")

    answer = Store(result.store).ask(_read_question(RESEARCH_QUESTION))
    agrees = expected == answer.patients if answer.answered else expected < MIN_PATIENTS
    print("\nAdults with type 2 diabetes and an HbA1c above 5.7% after starting metformin:")
    print(f"  ANSWER: {answer.message}")
    print(f"  Checked a second way, straight from the raw files: {'same result.' if agrees else 'DIFFERENT. Do not use this answer yet.'}")
    print(f"\nSaved to {args.out}: clinical.duckdb, report.md, rejects.csv")
    return 0 if agrees else 2


def _break(args) -> int:
    print("Running the pipeline on a sample, with and without bad rows ...")
    rows, questions = break_it(args.data, _read_question(RESEARCH_QUESTION))
    for heading, outcomes in (("BAD ROWS", rows), ("BAD QUESTIONS", questions)):
        print(f"\n{heading}")
        for outcome in outcomes:
            print(f"  [{'PASS' if outcome.passed else 'FAIL'}] {outcome.title}\n         -> {outcome.response}")
    failed = sum(not outcome.passed for outcome in rows + questions)
    print(f"\n{len(rows + questions) - failed} of {len(rows + questions)} handled as expected.")
    return 1 if failed else 0


def _ask(args) -> int:
    print(Store(args.store).ask(_read_question(args.question)).message)
    return 0


def _counts(args) -> int:
    for row in Store(args.store).counts(args.kind):
        print(f"{row['patients']:>7,}  {row['code']:<16}  {row['name'] if row['name'] != row['code'] else ''}")
    print(f"Groups under {MIN_PATIENTS} patients are not listed.")
    return 0


def _serve(args) -> int:
    import uvicorn

    from .api import create_app
    print(f"Interactive documentation: http://127.0.0.1:{args.port}/docs")
    uvicorn.run(create_app(args.store), host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
