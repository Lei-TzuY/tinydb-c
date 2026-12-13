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
import uuid
import re
import xml.etree.ElementTree as ET


def digest(path):
    # Deliberately normalize only CRLF to LF for checkout portability.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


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
            plan.append((path, "pytest", digest(path)))
            continue
        if item.get("mode") not in ("script", "both") or item.get("sha256") != digest(path):
            raise ValueError("legacy suite contract mismatch: " + path.name)
        plan.append((path, item["mode"], item["sha256"]))
    return plan


def ensure_test_executable_compatibility():
    """Refresh the Unix legacy Debug alias from the current root executable."""
    root = Path(__file__).resolve().parent.parent
    native = root / "build" / "tinydb"
    compat = root / "build" / "Debug" / "tinydb.exe"
    if os.name == "nt":
        return
    if not native.is_file():
        if compat.exists() or compat.is_symlink():
            raise ValueError("legacy executable exists without current native executable")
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


def coroutine_diagnostic(text):
    text = text.lower()
    return "coroutine" in text and "was never awaited" in text


def execution_complete(report):
    items = report.get("collected", [])
    results = report.get("reports", {})
    return (report.get("collection_finished") is True
            and report.get("exitstatus") == 0
            and not any(coroutine_diagnostic(w["message"]) for w in report.get("warnings", []))
            and bool(items) and len(set(items)) == len(items)
            and set(items) == set(results)
            and all(x.get("teardown") == "passed"
                    and x.get("setup") in ("passed", "skipped")
                    and (x.get("call") in ("passed", "skipped") or x.get("setup") == "skipped")
                    for x in results.values())
            and any(x.get("call") == "passed" for x in results.values()))


def junit_consistent(counts, execution):
    phases = list(execution.get("reports", {}).values())
    passed = sum(x.get("call") == "passed" for x in phases)
    skipped = sum(x.get("setup") == "skipped" or x.get("call") == "skipped" for x in phases)
    return (counts["tests"] == len(phases) and counts["passed"] == passed
            and counts["skipped"] == skipped and counts["failed"] == 0)


def run_lane(path, lane, directory, env, expected):
    cache = directory / (path.stem + "-" + lane + "-pycache")
    command = [sys.executable, "-X", "pycache_prefix=" + str(cache), "-B", str(path)]
    xml = directory / (path.stem + ".xml")
    internal = directory / (path.stem + ".execution.json")
    env = env.copy()
    if lane == "pytest":
        env["TINYDB_PYTEST_INTERNAL_RECEIPT"] = str(internal)
        env["PYTHONPATH"] = str(path.parent) + os.pathsep + env.get("PYTHONPATH", "")
        command = [sys.executable, "-X", "pycache_prefix=" + str(cache), "-B", "-m", "pytest", "-q", "-o", "addopts=",
                   "-W", "error::RuntimeWarning", "-W", "error::pytest.PytestUnraisableExceptionWarning",
                   "-p", "tinydb_receipt_plugin", "--junitxml", str(xml), str(path)]
    record = {"lane": lane, "command": command, "source_sha256": digest(path),
              "source_hash_algorithm": "sha256-crlf-normalized-to-lf"}
    if record["source_sha256"] != expected:
        return dict(record, **{"pass": False, "error": "source changed before execution"})
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        record.update(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)
        record["pass"] = result.returncode == 0 and digest(path) == expected
        if lane == "pytest":
            counts = junit_counts(xml) if xml.is_file() else {"tests": 0, "passed": 0, "failed": 0, "skipped": 0}
            execution = json.loads(internal.read_text(encoding="utf-8")) if internal.is_file() else {}
            record["junit"] = counts
            record["junit_sha256"] = hashlib.sha256(xml.read_bytes()).hexdigest() if xml.is_file() else None
            record["execution"] = execution
            record["pass"] = (record["pass"] and counts["passed"] > 0 and counts["failed"] == 0
                              and counts["tests"] == len(execution.get("collected", []))
                              and execution_complete(execution)
                              and junit_consistent(counts, execution)
                              and not coroutine_diagnostic(result.stdout + "\n" + result.stderr))
        else:
            record["scope"] = "legacy process exit only; assertion coverage not certified"
    except (OSError, ET.ParseError, ValueError) as exc:
        record.update({"pass": False, "error": str(exc)})
    return record


def publish(receipt):
    output = os.environ.get("TINYDB_SUITE_RECEIPT")
    if output:
        dest = Path(output)
        temp = dest.with_name(dest.name + "." + receipt["run_id"] + ".tmp")
        temp.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        temp.replace(dest)


def run_suites():
    base = Path(__file__).resolve().parent
    invocation = os.environ.get("TINYDB_INVOCATION_ID") or uuid.uuid4().hex
    candidate = os.environ.get("TINYDB_CANDIDATE_SHA")
    receipt = {"schema": 2, "run_id": invocation, "candidate_sha": candidate, "complete": False,
               "planned": 0, "passed": 0, "failed": 0, "results": []}
    publish(receipt)
    try:
        if os.environ.get("TINYDB_SUITE_RECEIPT") and (
                not re.fullmatch(r"[0-9a-f]{32}", invocation)
                or not candidate or not re.fullmatch(r"[0-9a-f]{40}", candidate)):
            raise ValueError("receipt requires externally supplied invocation ID and candidate SHA")
        plan = execution_plan(base)
        contract = base / "suite_contract.json"
        contract_hash = digest(contract) if contract.is_file() else None
        receipt["plan"] = [{"suite": path.name, "mode": mode, "sha256": expected}
                           for path, mode, expected in plan]
        if any(mode != "script" for _, mode, _ in plan) and importlib.util.find_spec("pytest") is None:
            raise ValueError("pytest required; python -m pip install -r tests/requirements.txt")
        ensure_test_executable_compatibility()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        receipt["preflight_error"] = str(exc)
        publish(receipt)
        print(f"FAIL: {exc}")
        return 1
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    results = receipt["results"]
    receipt["planned"] = len(plan)
    publish(receipt)
    passed = failed = 0
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="tinydb-suite-") as td:
        directory = Path(td)
        for path, mode, expected in plan:
            print(f"Running {path.name:<32} [{mode}] ... ", end="", flush=True)
            lanes = ("pytest", "script") if mode == "both" else (mode,)
            records = [run_lane(path, lane, directory, env, expected) for lane in lanes]
            ok = all(r["pass"] for r in records)
            print("PASS" if ok else "FAIL")
            for record in records:
                if not record["pass"]:
                    print(record.get("stdout", ""), record.get("stderr", ""), record.get("error", ""))
            passed += int(ok)
            failed += int(not ok)
            results.append({"suite": path.name, "mode": mode, "pass": ok, "lanes": records})
            receipt.update(complete=False, passed=passed, failed=failed)
            publish(receipt)
        drift = []
        for index, (path, mode, expected) in enumerate(plan):
            try:
                changed = digest(path) != expected
            except OSError:
                changed = True
            if changed:
                drift.append(path.name)
                if results[index]["pass"]:
                    results[index]["pass"] = False
                    passed -= 1
                    failed += 1
        try:
            final_plan = execution_plan(base)
            inventory_changed = final_plan != plan or (
                (digest(contract) if contract.is_file() else None) != contract_hash)
        except (OSError, ValueError, TypeError, AttributeError):
            inventory_changed = True
        receipt.update(complete=True, passed=passed, failed=failed, final_source_drift=drift,
                       inventory_changed=inventory_changed,
                       accepted=failed == 0 and not inventory_changed)
        publish(receipt)
    print(f"Summary: {passed} passed, {failed} failed in {time.time() - start:.2f}s")
    return int(failed != 0 or inventory_changed)


def main():
    # Exclusive ownership for a shared output path. A stale lock after hard
    # termination requires explicit operator cleanup; never steal it.
    output = os.environ.get("TINYDB_SUITE_RECEIPT")
    if not output:
        return run_suites()
    dest = Path(output).resolve()
    # Use the same canonical destination throughout the invocation (including junction aliases).
    os.environ["TINYDB_SUITE_RECEIPT"] = str(dest)
    lock = dest.with_name(dest.name + ".lock")
    try:
        with lock.open("x", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    except FileExistsError:
        print("FAIL: receipt destination already locked")
        return 1
    try:
        return run_suites()
    finally:
        lock.unlink()


if __name__ == "__main__":
    sys.exit(main())
