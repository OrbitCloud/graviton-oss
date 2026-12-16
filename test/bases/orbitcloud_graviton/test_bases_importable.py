"""Every base must be importable from the project environment.

The orbitcloud_graviton namespace is split over bases/ and components/, so the editable
install has to put both roots on sys.path. Without this test nothing imports a base, and a
missing bases/ root goes unnoticed until a stack fails to import it.

The imports run in a fresh interpreter: some component tests replace modules such as
orbitcloud_graviton.az_app with stubs in sys.modules, which would break a real import here.
"""

import subprocess
import sys
from pathlib import Path

BASES_ROOT = Path(__file__).resolve().parents[3] / "bases" / "orbitcloud_graviton"
BASES = sorted(path.parent.name for path in BASES_ROOT.glob("*/__init__.py"))

IMPORT_ALL = """
import importlib, sys, traceback

failed = 0
for name in sys.argv[1:]:
    try:
        importlib.import_module(f"orbitcloud_graviton.{name}")
    except Exception:
        failed += 1
        print(f"--- orbitcloud_graviton.{name}", file=sys.stderr)
        traceback.print_exc()
sys.exit(failed)
"""


def test_bases_are_discovered():
    assert BASES, f"no bases found under {BASES_ROOT}"


def test_bases_are_importable():
    result = subprocess.run(
        [sys.executable, "-I", "-c", IMPORT_ALL, *BASES],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
