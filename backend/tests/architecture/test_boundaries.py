"""Import-linter contracts for module boundaries."""

import subprocess
import sys
from pathlib import Path

from testsupport import ROOT


def _lint_imports_executable() -> Path:
    folder = Path(sys.executable).parent
    for name in ("lint-imports.exe", "lint-imports"):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    raise AssertionError("lint-imports is not installed")


def test_import_boundaries() -> None:
    completed = subprocess.run(
        [str(_lint_imports_executable())],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
