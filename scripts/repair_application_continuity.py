"""Audit outstanding applications locally. No scheduling, sending or notification."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from autoapply.application_continuity import reconcile

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit each verified repair")
    args = parser.parse_args()
    for app_id, result in reconcile(apply=args.apply):
        print(app_id, result)
