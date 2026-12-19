"""End-to-end subprocess checks for the explicit execution contract."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

RUNNER = Path(__file__).with_name("run_all.py")


def run_fixture(tmp_path, suites, modes=None, without_pytest=False, corrupt=False, locked=False, prime_cache=False):
    tests = tmp_path / "tests"
    tests.mkdir()
    shutil.copyfile(RUNNER, tests / "run_all.py")
    shutil.copyfile(RUNNER.with_name("tinydb_receipt_plugin.py"), tests / "tinydb_receipt_plugin.py")
    for name, source in suites.items():
        (tests / name).write_text(source, encoding="utf-8")
    legacy = {name: {"mode": mode, "sha256": hashlib.sha256(suites[name].encode()).hexdigest()}
              for name, mode in (modes or {}).items()}
    if corrupt:
        next(iter(legacy.values()))["sha256"] = "bad"
    (tests / "suite_contract.json").write_text(json.dumps({"schema": 1, "legacy": legacy}))
    if prime_cache:
        source = tests / "test_case.py"
        original = source.read_text()
        passing = original.replace("False", "True ")
        assert len(passing) == len(original)
        source.write_text(passing)
        timestamp = source.stat().st_mtime_ns
        subprocess.run([sys.executable, "-m", "pytest", "-q", str(source)],
                       cwd=tmp_path, capture_output=True, check=True, timeout=60)
        source.write_text(original)
        os.utime(source, ns=(timestamp, timestamp))
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({"complete": True, "passed": 999}))
    if locked:
        receipt.with_name(receipt.name + ".lock").write_text("existing-owner")
    environment = os.environ.copy()
    environment["TINYDB_SUITE_RECEIPT"] = str(receipt)
    environment["TINYDB_INVOCATION_ID"] = "a" * 32
    environment["TINYDB_CANDIDATE_SHA"] = "b" * 40
    command = [sys.executable]
    if without_pytest:
        command.append("-S")
        environment.pop("PYTHONPATH", None)
    result = subprocess.run(command + [str(tests / "run_all.py")], cwd=tmp_path,
                            env=environment, capture_output=True, text=True, timeout=60)
    return result.returncode, result.stdout + result.stderr, json.loads(receipt.read_text()) if receipt.exists() else None


@pytest.mark.parametrize("source", [
    "class TestProbe:\n    def test_failure(self):\n        assert False, 'CLASS_FAILURE'\n",
    "def test_failure():\n    assert False\nif __name__ == '__main__':\n    pass\n",
    "def test_failure():\n    assert False\nif __name__ == '__main__':\n    try: test_failure()\n    except AssertionError: pass\n",
    "async def test_failure():\n    assert False\nif __name__ == '__main__':\n    test_failure()\n",
    "import sys\ndef test_failure():\n    assert False\nif __name__ == '__main__':\n    sys.exit(0)\n    test_failure()\n",
    "def test_hidden(): pass\ntest_hidden.__test__ = False\n",
    "import pytest\n@pytest.mark.skip\ndef test_skip(): pass\n",
    "raise RuntimeError('COLLECTION_FAILURE')\ndef test_case(): pass\n",
    "def broken(:\n",
    "import pytest\ndef test_a(): pass\ndef test_b(): pytest.exit('premature', returncode=0)\ndef test_c(): assert False\n",
    "async def helper(): pass\ndef test_case(): helper()\n",
])
def test_invalid_or_failing_pytest_lanes_fail(tmp_path, source):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": source})
    assert rc != 0, output
    assert receipt["complete"] and receipt["failed"] == 1


def test_both_lanes_independent(tmp_path):
    source = "from pathlib import Path\ndef test_case(): assert False\nif __name__ == '__main__': Path('script-ran').write_text('yes')\n"
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": source}, {"test_case.py": "both"})
    assert rc != 0, output
    assert (tmp_path / "script-ran").is_file()
    assert [x["pass"] for x in receipt["results"][0]["lanes"]] == [False, True]


def test_valid_both_lanes(tmp_path):
    source = "from pathlib import Path\ndef test_case(): assert True\ndef main(): Path('script-ran').write_text('yes')\nif __name__ == '__main__': raise SystemExit(main())\n"
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": source}, {"test_case.py": "both"})
    assert rc == 0, output
    assert (tmp_path / "script-ran").is_file()
    assert receipt["results"][0]["lanes"][0]["junit"]["passed"] == 1


def test_script_failure_and_success_are_recorded(tmp_path):
    suites = {"test_a.py": "raise AssertionError('SCRIPT_FAILURE')\n", "test_b.py": "print('SCRIPT_EXECUTED')\n"}
    rc, output, receipt = run_fixture(tmp_path, suites, {n: "script" for n in suites})
    assert rc != 0 and "SCRIPT_FAILURE" in output
    assert receipt["complete"] and receipt["passed"] == receipt["failed"] == 1
    assert "assertion coverage not certified" in receipt["results"][1]["lanes"][0]["scope"]


def test_new_empty_script_is_not_implicitly_trusted(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_empty.py": "print('nothing')\n"})
    assert rc != 0 and receipt["failed"] == 1


def test_contract_hash_mismatch_fails_closed(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "pass\n"}, {"test_case.py": "script"}, corrupt=True)
    assert rc != 0 and "contract mismatch" in output and not receipt["complete"] and receipt["passed"] == 0


def test_pytest_fixtures_and_receipt(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "def test_case(tmp_path): assert tmp_path.is_dir()\n"})
    assert rc == 0, output
    lane = receipt["results"][0]["lanes"][0]
    assert lane["junit"]["passed"] == 1 and lane["junit_sha256"]


def test_missing_pytest(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "def test_case(): pass\n"}, without_pytest=True)
    assert rc != 0 and "pip install -r" in output and not receipt["complete"] and receipt["passed"] == 0


def test_no_suites(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {})
    assert rc != 0 and "no Tiny Database test suites found" in output


def test_earlier_script_cannot_change_later_authorized_source(tmp_path):
    suites = {"test_a.py": "from pathlib import Path\nPath('tests/test_b.py').write_text('print(123)')\n",
              "test_b.py": "print('original')\n"}
    rc, output, receipt = run_fixture(tmp_path, suites, {n: "script" for n in suites})
    assert rc != 0, output
    assert receipt["results"][1]["lanes"][0]["error"] == "source changed before execution"


def test_final_source_drift_rejects_prior_pass(tmp_path):
    suites = {"test_a.py": "print('original')\n",
              "test_b.py": "from pathlib import Path\nPath('tests/test_a.py').write_text('print(123)')\n"}
    rc, output, receipt = run_fixture(tmp_path, suites, {n: "script" for n in suites})
    assert rc != 0, output
    assert receipt["final_source_drift"] == ["test_a.py"]
    assert receipt["failed"] == 1


def test_stale_assertion_rewrite_cache_cannot_mask_failure(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "def test_case(): assert False\n"}, prime_cache=True)
    assert rc != 0, output
    assert receipt["failed"] == 1


def test_shutdown_unawaited_coroutine_is_not_pass(tmp_path):
    source = "pending = []\nasync def helper(): pass\ndef test_case(): pending.append(helper())\n"
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": source})
    assert rc != 0, output
    assert receipt["failed"] == 1


def test_existing_receipt_owner_is_not_overwritten(tmp_path):
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "def test_case(): pass\n"}, locked=True)
    assert rc != 0 and "already locked" in output
    assert receipt["passed"] == 999
    assert (tmp_path / "receipt.json.lock").read_text() == "existing-owner"


def test_warning_filter_cannot_hide_coroutine(tmp_path):
    source = "import pytest\nasync def helper(): pass\n@pytest.mark.filterwarnings('default::RuntimeWarning')\ndef test_case(): helper()\n"
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": source})
    assert rc != 0, output
    assert receipt["failed"] == 1


def test_new_suite_changes_final_inventory(tmp_path):
    source = "from pathlib import Path\nPath('tests/test_new.py').write_text('def test_new(): assert False')\n"
    rc, output, receipt = run_fixture(tmp_path, {"test_a.py": source}, {"test_a.py": "script"})
    assert rc != 0, output
    assert receipt["inventory_changed"] and not receipt["accepted"]


def test_external_invocation_binding(tmp_path):
    from acceptance_runner import validate
    rc, output, receipt = run_fixture(tmp_path, {"test_case.py": "def test_case(): pass\n"})
    assert rc == 0, output
    assert validate(receipt, "a" * 32, "b" * 40, rc)
    assert not validate(receipt, "c" * 32, "b" * 40, rc)
    assert not validate(receipt, "a" * 32, "c" * 40, rc)
    assert not validate(receipt, "a" * 32, "b" * 40, 1)


def test_candidate_inventory_rejects_missing_tracked_suite(tmp_path):
    from acceptance_runner import candidate_inventory, inventory_matches
    root = tmp_path
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "tests").mkdir()
    for name in ("test_a.py", "test_b.py"):
        (root / "tests" / name).write_text("def test_case(): pass")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    tree = subprocess.check_output(["git", "write-tree"], cwd=root, text=True).strip()
    expected = candidate_inventory(root, tree)
    assert expected == ["test_a.py", "test_b.py"]
    assert inventory_matches(root, expected)
    (root / "tests/test_b.py").unlink()
    assert not inventory_matches(root, expected)


def test_junit_outcomes_must_match_node_phases():
    from run_all import junit_consistent
    execution = {"reports": {"a": {"setup": "passed", "call": "passed", "teardown": "passed"},
                             "b": {"setup": "passed", "call": "passed", "teardown": "passed"}}}
    assert junit_consistent({"tests": 2, "passed": 2, "skipped": 0, "failed": 0}, execution)
    assert not junit_consistent({"tests": 2, "passed": 1, "skipped": 1, "failed": 0}, execution)
