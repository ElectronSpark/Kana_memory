"""Run deep validation and emit per-template review leads. No learner library required."""
import argparse
import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.content_pack import validate_pack  # noqa: E402


def issues(path):
    rows = []
    validate_pack(path, deep=True, link_review=rows)
    return {tuple(r[k] for k in ("target", "kind", "fingerprint", "source", "reason", "field", "detail"))
            for r in rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path, help="Teaching SQLite database")
    parser.add_argument("--baseline", type=Path, help="Show only new review leads by binding and field")
    args = parser.parse_args()
    current = issues(args.pack)
    if args.baseline:
        current -= issues(args.baseline)
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    out.writerow(("content_id", "kind", "template_sha256", "source", "reason", "field", "detail"))
    out.writerows(sorted(current))


if __name__ == "__main__":
    main()
