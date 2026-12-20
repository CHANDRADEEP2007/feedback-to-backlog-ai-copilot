"""Run with python -m eval.lab from the project root."""
import argparse
import json
from dataclasses import replace
from pathlib import Path

from src.config import Settings
from src.release_eval import benchmark, calibrate, compare, outcomes, queue, read_csv


def load(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("release")
    run.add_argument("output", type=Path)
    run.add_argument("--model", default="local")
    run.add_argument("--judge")
    run.add_argument("--threshold", type=float)
    diff = commands.add_parser("compare")
    diff.add_argument("baseline")
    diff.add_argument("candidate")
    export = commands.add_parser("queue")
    export.add_argument("run")
    export.add_argument("output")
    fit = commands.add_parser("calibrate")
    fit.add_argument("run")
    fit.add_argument("labels", nargs="+")
    live = commands.add_parser("outcomes")
    live.add_argument("events")
    live.add_argument("runs", nargs="+")
    a = parser.parse_args()
    if a.command == "run":
        settings = Settings()
        if a.threshold is not None:
            settings = replace(settings, dedup_threshold=a.threshold)
        if not 0 <= settings.dedup_threshold <= 100 or a.output.exists():
            parser.error("Use a threshold from 0 to 100 and a new output path")
        report = benchmark(settings, a.release, a.model, a.judge)
        a.output.parent.mkdir(parents=True, exist_ok=True)
        with a.output.open("x", encoding="utf8") as stream:
            json.dump(report, stream, indent=2)
        result = report["metrics"]
    elif a.command == "queue":
        queue(load(a.run), a.output)
        return 0
    elif a.command == "compare":
        result = compare(load(a.baseline), load(a.candidate))
    elif a.command == "calibrate":
        result = calibrate(load(a.run), [row for p in a.labels for row in read_csv(p)])
    else:
        result = outcomes([load(p) for p in a.runs], read_csv(a.events))
    print(json.dumps(result, indent=2))
    return int(result.get("passed") is False or result.get("status", "complete") != "complete")


if __name__ == "__main__":
    raise SystemExit(main())

