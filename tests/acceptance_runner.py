"""Trusted invocation launcher; receipt acceptance is not a security sandbox."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


def validate(receipt, invocation, candidate, process_rc):
    if (process_rc != 0 or receipt.get("schema") != 2
            or receipt.get("run_id") != invocation or receipt.get("candidate_sha") != candidate
            or receipt.get("complete") is not True or receipt.get("accepted") is not True
            or receipt.get("failed") != 0 or receipt.get("inventory_changed") is not False):
        return False
    plan, results = receipt.get("plan", []), receipt.get("results", [])
    if not plan or len(plan) != len(results) or len(plan) != receipt.get("planned") or len(plan) != receipt.get("passed"):
        return False
    if len({x["suite"] for x in plan}) != len(plan):
        return False
    for expected, result in zip(plan, results):
        mode = expected["mode"]
        lanes = ["pytest", "script"] if mode == "both" else [mode]
        if (result["suite"] != expected["suite"] or result["mode"] != mode
                or not result["pass"] or [x["lane"] for x in result["lanes"]] != lanes
                or any(x.get("pass") is not True or x.get("source_sha256") != expected["sha256"]
                       for x in result["lanes"])):
            return False
    return True


def candidate_inventory(root, candidate):
    names = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", candidate, "--", "tests"],
        cwd=root, text=True).splitlines()
    return sorted(Path(name).name for name in names
                  if name.count("/") == 1 and name.startswith("tests/test_") and name.endswith(".py"))


def inventory_matches(root, expected):
    return sorted(p.name for p in (root / "tests").glob("test_*.py")) == expected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt-dir", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, text=True).strip():
        raise SystemExit("tracked worktree is dirty")
    expected = candidate_inventory(root, candidate)
    if not expected or not inventory_matches(root, expected):
        raise SystemExit("candidate suite inventory mismatch")
    invocation = uuid.uuid4().hex
    directory = Path(args.receipt_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    receipt_path = directory / (invocation + ".json")
    if receipt_path.exists():
        raise SystemExit("invocation collision")
    env = os.environ.copy()
    env.update(TINYDB_INVOCATION_ID=invocation, TINYDB_CANDIDATE_SHA=candidate,
               TINYDB_SUITE_RECEIPT=str(receipt_path))
    print("INVOCATION", invocation, candidate, str(receipt_path), flush=True)
    result = subprocess.run([sys.executable, str(root / "tests/run_all.py")], cwd=root, env=env)
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        ok = validate(receipt, invocation, candidate, result.returncode)
        ok = ok and [x["suite"] for x in receipt.get("plan", [])] == expected
        ok = ok and inventory_matches(root, expected)
        ok = ok and subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip() == candidate
        ok = ok and not subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, text=True).strip()
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    print("ACCEPTANCE", "PASS" if ok else "FAIL", flush=True)
    return int(not ok)


if __name__ == "__main__":
    sys.exit(main())
