import ast
import glob
import importlib.util
import os
import shutil
import subprocess
import sys
import time


def ensure_test_executable_compatibility():
    """Make legacy Windows-oriented test paths work with Unix CMake layouts."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    native_exe = os.path.join(repo_root, "build", "tinydb")
    compat_exe = os.path.join(repo_root, "build", "Debug", "tinydb.exe")

    if os.name == "nt" or os.path.exists(compat_exe) or not os.path.exists(native_exe):
        return

    os.makedirs(os.path.dirname(compat_exe), exist_ok=True)
    try:
        os.symlink(native_exe, compat_exe)
    except (OSError, NotImplementedError):
        shutil.copy2(native_exe, compat_exe)


def _main_guard(node):
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    comparison = node.test
    if len(comparison.ops) != 1 or not isinstance(comparison.ops[0], ast.Eq):
        return False
    left, right = comparison.left, comparison.comparators[0]
    return any(isinstance(name, ast.Name) and name.id == "__name__"
               and isinstance(value, ast.Constant) and value.value == "__main__"
               for name, value in ((left, right), (right, left)))


def _direct_calls(statements):
    """Recognize explicit calls, not calls hidden inside conditional branches."""
    names = set()
    for statement in statements:
        if isinstance(statement, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            break
        if isinstance(statement, ast.Try):
            names.update(_direct_calls(statement.body))
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            func = statement.value.func
            if isinstance(func, ast.Name):
                names.add(func.id)
            elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
                names.add(func.value.id + "." + func.attr)
    return names


def uses_pytest(test_file):
    """Collect unguarded tests; reject ambiguous mixed entry-point suites."""
    with open(test_file, encoding="utf-8") as source:
        try:
            module = ast.parse(source.read(), filename=test_file)
        except SyntaxError:
            return False

    functions = {node.name: node for node in module.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    tests = {name for name in functions if name.startswith("test_")}
    classes = [node for node in module.body if isinstance(node, ast.ClassDef)
               and (node.name.startswith("Test") or any(
                   isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and child.name.startswith("test_") for child in node.body))]
    guards = [node for node in module.body if _main_guard(node)]
    if not guards:
        return bool(tests or classes)
    if not tests and not classes:
        return False

    calls = set()
    for guard in guards:
        calls.update(_direct_calls(guard.body))
    # Preserve established main() entry points where every test is explicitly called.
    pending = list(calls & functions.keys())
    visited = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        nested = _direct_calls(functions[name].body)
        calls.update(nested)
        pending.extend(nested & functions.keys() - visited)

    def is_unittest_class(node):
        return any((isinstance(base, ast.Name) and base.id == "TestCase")
                   or (isinstance(base, ast.Attribute) and base.attr == "TestCase"
                       and isinstance(base.value, ast.Name) and base.value.id == "unittest")
                   for base in node.bases)

    if (tests <= calls and (not classes or
            ("unittest.main" in calls and all(is_unittest_class(c) for c in classes)))):
        return False
    raise ValueError("ambiguous guarded test suite: " + os.path.basename(test_file)
                     + "; make every script test explicit or remove the main guard for pytest")


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    test_files = sorted(glob.glob(os.path.join(base_dir, "test_*.py")))
    try:
        pytest_files = {path for path in test_files if uses_pytest(path)}
    except ValueError as exc:
        print(f"FAIL: {exc}")
        sys.exit(1)

    if not test_files:
        print("FAIL: no Tiny Database test suites found")
        sys.exit(1)
    if pytest_files and importlib.util.find_spec("pytest") is None:
        print("FAIL: function suites require pytest; install test dependencies with:")
        print("python -m pip install -r tests/requirements.txt")
        sys.exit(1)

    ensure_test_executable_compatibility()

    print(f"==================================================")
    print(f"Running {len(test_files)} Tiny Database test suites...")
    print(f"{len(test_files) - len(pytest_files)} script suites, "
          f"{len(pytest_files)} pytest suites")
    print(f"==================================================")

    passed = 0
    failed = 0
    start_time = time.time()

    for test_file in test_files:
        name = os.path.basename(test_file)
        print(f"Running {name:<32} ... ", end="", flush=True)
        t0 = time.time()
        command = [sys.executable, test_file]
        if test_file in pytest_files:
            command = [sys.executable, "-m", "pytest", "-q", test_file]
        res = subprocess.run(command, capture_output=True, text=True)
        dt = time.time() - t0

        if res.returncode == 0:
            print(f"PASS ({dt:.2f}s)")
            if test_file in pytest_files:
                print(res.stdout, end="")
            passed += 1
        else:
            print(f"FAIL ({dt:.2f}s)")
            print("----------------- STDOUT -----------------")
            print(res.stdout)
            print("----------------- STDERR -----------------")
            print(res.stderr)
            print("------------------------------------------")
            failed += 1

    print(f"==================================================")
    print(f"Summary: {passed} passed, {failed} failed in {time.time() - start_time:.2f}s")
    print(f"==================================================")

    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
