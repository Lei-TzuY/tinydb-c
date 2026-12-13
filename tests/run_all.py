"""Run explicit legacy entry points and collect Python tests independently.

A script exit receipt is not evidence of assertion coverage. Pytest lanes require
nonempty passing JUnit evidence. No fallback to script when collection fails.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


def digest(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest()


def execution_plan(base):
    suites = sorted(base.glob("test_*.py"))
    if not suites:
        raise ValueError("no Tiny Database test suites found")
    contract = base / "suite_contract.json"
    data = json.loads(contract.read_text(encoding="utf-8")) if contract.exists() else {"schema": 1, "legacy": {}}
    if data.get("schema") != 1 or not isinstance(data.get("legacy"), dict):
        raise ValueError("invalid suite contract")
    legacy = data["legacy"]
    if not set(legacy) <= {p.name for p in suites}:
        raise ValueError("stale suite contract entry")
    plan = []
    for path in suites:
        item = legacy.get(path.name)
        if item is None:
            plan.append((path, "pytest"))
            continue
        if item.get("mode") not in ("script", "both") or item.get("sha256") != digest(path):
            raise ValueError("legacy suite contract mismatch: " + path.name)
        plan.append((path, item["mode"]))
    return plan


def ensure_test_executable_compatibility():
    """Refresh the Unix legacy Debug alias from the current root executable."""
    root = Path(__file__).resolve().parent.parent
    native = root / "build" / "tinydb"
    compat = root / "build" / "Debug" / "tinydb.exe"
    if os.name == "nt" or not native.is_file():
        return
    compat.parent.mkdir(parents=True, exist_ok=True)
    if compat.is_symlink():
        if compat.resolve() != native.resolve():
            raise ValueError("unexpected legacy executable symlink")
        return
    if compat.exists():
        if not compat.is_file() or hashlib.sha256(compat.read_bytes()).digest() != hashlib.sha256(native.read_bytes()).digest():
            raise ValueError("stale legacy executable; use a clean build directory")
        return
    try:
        compat.symlink_to(native)
    except (OSError, NotImplementedError):
        shutil.copy2(native, compat)


def junit_counts(path):
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    counts = {"tests": len(cases), "passed": 0, "failed": 0, "skipped": 0}
    for case in cases:
        if case.find("failure") is not None or case.find("error") is not None:
            counts["failed"] += 1
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["passed"] += 1
    return counts


def run_lane(path, lane, directory, env):
    command = [sys.executable, str(path)]
    xml = directory / (path.stem + ".xml")
    if lane == "pytest":
        command = [sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-W", "error::pytest.PytestUnhandledCoroutineWarning", "--junitxml", str(xml), str(path)]
    record = {"lane": lane, "command": command, "source_sha256": digest(path)}
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        record.update(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)
        record["pass"] = result.returncode == 0
        if lane == "pytest":
            counts = junit_counts(xml) if xml.is_file() else {"tests": 0, "passed": 0, "failed": 0, "skipped": 0}
            record["junit"] = counts
            record["junit_sha256"] = hashlib.sha256(xml.read_bytes()).hexdigest() if xml.is_file() else None
            record["pass"] = record["pass"] and counts["passed"] > 0 and counts["failed"] == 0
        else:
            record["scope"] = "legacy process exit only; assertion coverage not certified"
    except (OSError, ET.ParseError, ValueError) as exc:
        record.update({"pass": False, "error": str(exc)})
    return record


def main():
    base = Path(__file__).resolve().parent
    try:
        plan = execution_plan(base)
        if any(mode != "script" for _, mode in plan) and importlib.util.find_spec("pytest") is None:
            raise ValueError("pytest required; python -m pip install -r tests/requirements.txt")
        ensure_test_executable_compatibility()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"FAIL: {exc}")
        return 1
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    results = []
    passed = failed = 0
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="tinydb-suite-") as td:
        directory = Path(td)
        for path, mode in plan:
            print(f"Running {path.name:<32} [{mode}] ... ", end="", flush=True)
            lanes = ("pytest", "script") if mode == "both" else (mode,)
            records = [run_lane(path, lane, directory, env) for lane in lanes]
            ok = all(r["pass"] for r in records)
            print("PASS" if ok else "FAIL")
            for record in records:
                if not record["pass"]:
                    print(record.get("stdout", ""), record.get("stderr", ""), record.get("error", ""))
            passed += int(ok)
            failed += int(not ok)
            results.append({"suite": path.name, "mode": mode, "pass": ok, "lanes": records})
            receipt = {"schema": 1, "complete": len(results) == len(plan), "planned": len(plan), "passed": passed, "failed": failed, "results": results}
            output = os.environ.get("TINYDB_SUITE_RECEIPT")
            if output:
                dest = Path(output)
                temp = dest.with_name(dest.name + ".tmp")
                temp.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
                temp.replace(dest)
    print(f"Summary: {passed} passed, {failed} failed in {time.time() - start:.2f}s")
    return int(failed != 0)


if __name__ == "__main__":
    sys.exit(main())
