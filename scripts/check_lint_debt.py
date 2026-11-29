"""Fail only when lint debt grows beyond the recorded baseline.

The repository carries pre-existing Ruff findings. This gate records them in
``scripts/lint_baseline.json`` and blocks new debt, with extra attention to
undefined names and redefinitions that can hide real defects.
"""
from __future__ import annotations

import collections
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "lint_baseline.json"
CRITICAL = ("F821", "F811", "F823", "F841")


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", ".", "--output-format", "json"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )
    try:
        findings = json.loads(result.stdout)
    except json.JSONDecodeError:
        print(result.stdout[-2000:], result.stderr[-2000:])
        return 2
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    by_code = collections.Counter(item["code"] for item in findings)
    failures = []
    if len(findings) > baseline["total"]:
        failures.append(f"total findings {len(findings)} > baseline {baseline['total']}")
    for code in CRITICAL:
        current = by_code.get(code, 0)
        allowed = baseline["by_code"].get(code, 0)
        if current > allowed:
            failures.append(f"{code} {current} > baseline {allowed}")
    if failures:
        print("Lint debt gate failed:")
        for failure in failures:
            print(" -", failure)
        return 1
    print(f"Lint debt gate passed: {len(findings)} findings (baseline {baseline['total']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
