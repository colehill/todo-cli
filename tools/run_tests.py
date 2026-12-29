#!/usr/bin/env python3
"""Run the pytest-style test suite without requiring third-party packages.

Every test in ``tests/test_*.py`` is a plain function with no fixtures, so
pytest can collect it directly when installed.  This runner provides the same
basic discovery and reporting in fully offline environments.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import time
import traceback
from pathlib import Path
from types import ModuleType
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def discover_modules(keyword: str | None) -> list[ModuleType]:
    modules: list[ModuleType] = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        module_name = f"tests.{path.stem}"
        if keyword and keyword.lower() not in module_name.lower():
            continue
        modules.append(importlib.import_module(module_name))
    return modules


def discover_tests(module: ModuleType, keyword: str | None) -> list[Callable[[], None]]:
    tests: list[Callable[[], None]] = []
    for name, value in module.__dict__.items():
        if not name.startswith("test_") or not callable(value):
            continue
        if getattr(value, "__module__", None) != module.__name__:
            continue
        qualified = f"{module.__name__}::{name}"
        if keyword and keyword.lower() not in qualified.lower():
            continue
        tests.append(value)
    return tests


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-k", "--keyword", help="Only run tests matching this substring")
    parser.add_argument("-q", "--quiet", action="store_true", help="Only print failures and summary")
    parser.add_argument(
        "--fail-fast", action="store_true", help="Stop after the first failing test"
    )
    args = parser.parse_args(argv)

    started = time.perf_counter()
    passed = 0
    failed = 0
    failures: list[tuple[str, str]] = []

    try:
        modules = discover_modules(args.keyword)
    except Exception:
        traceback.print_exc()
        print("Test discovery failed.", file=sys.stderr)
        return 1

    for module in modules:
        for test in discover_tests(module, args.keyword):
            qualified = f"{module.__name__}::{test.__name__}"
            try:
                test()
            except BaseException:
                failed += 1
                formatted = traceback.format_exc()
                failures.append((qualified, formatted))
                print(f"FAIL {qualified}")
                if not args.quiet:
                    print(formatted, end="")
                if args.fail_fast:
                    break
            else:
                passed += 1
                if not args.quiet:
                    print(f"PASS {qualified}")
        if args.fail_fast and failures:
            break

    elapsed = time.perf_counter() - started
    if failures and args.quiet:
        print("\nFailures:")
        for qualified, formatted in failures:
            print(f"\n--- {qualified} ---")
            print(formatted, end="")
    total = passed + failed
    print(f"\n{passed} passed, {failed} failed, {total} total in {elapsed:.3f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
