import argparse
import json
import re
import sys
from pathlib import Path


def is_token(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_.:-]+", value))


def evaluate(snapshot, repository, pr, head, version):
    if not isinstance(snapshot, dict):
        return False
    if not (
        snapshot.get("repository") == repository
        and type(snapshot.get("pr")) is int
        and snapshot["pr"] == pr
        and re.fullmatch(r"[0-9a-f]{40}", head)
        and snapshot.get("head") == head
        and is_token(version)
        and snapshot.get("agreement_version") == version
        and snapshot.get("inventory_complete") is True
    ):
        return False

    participants = snapshot.get("participants")
    decisions = snapshot.get("decisions")
    if not isinstance(participants, list) or not participants:
        return False
    if not all(is_token(participant) for participant in participants):
        return False
    if len(set(participants)) != len(participants) or not isinstance(decisions, dict):
        return False
    if set(participants) != set(decisions):
        return False

    for record in decisions.values():
        if not isinstance(record, dict) or record.get("verified") is not True:
            return False
        if record.get("head") != head or record.get("agreement_version") != version:
            return False
        if record.get("decision") not in ("assignment", "approved_exception"):
            return False
    return True


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Offline contribution-assignment preview"
    )
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    try:
        snapshot = json.loads(
            args.snapshot.read_text(), object_pairs_hook=unique_object
        )
        complete = evaluate(snapshot, args.repository, args.pr, args.head, args.version)
    except (OSError, ValueError, UnicodeError):
        print("PREVIEW INVALID: unable to read snapshot", file=sys.stderr)
        return 2
    if not complete:
        print("PREVIEW PENDING: incomplete or stale verification")
        return 1
    print(
        "PREVIEW PASS: synthetic verification contract satisfied; not legal clearance"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
