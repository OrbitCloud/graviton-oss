"""Check an installed orbitcloud_graviton wheel against the source tree.

Run it with the interpreter of a clean venv that has only the wheel (and its dependencies)
installed, in isolated mode so the checkout itself is not importable:

    <venv>/bin/python -I bin/check_wheel.py <repo root>

It fails when:
- orbitcloud_graviton is not an implicit namespace package, or is imported from the checkout,
- a file tracked under bases/orbitcloud_graviton or components/orbitcloud_graviton is missing
  from the wheel, or the wheel ships a file under orbitcloud_graviton that is not tracked,
- any brick fails to import.
"""

import importlib
import importlib.metadata
import subprocess
import sys
import traceback
from pathlib import Path

NAMESPACE = "orbitcloud_graviton"
ROOTS = ("bases", "components")


def tracked_files(repo: Path) -> set[str]:
    """Files git tracks under both namespace roots, as paths inside the wheel."""
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", *(f"{root}/{NAMESPACE}" for root in ROOTS)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {path.split("/", 1)[1] for path in out.split("\0") if path}


def main(repo: Path) -> int:
    errors: list[str] = []

    namespace = importlib.import_module(NAMESPACE)
    if getattr(namespace, "__file__", None) is not None:
        errors.append(f"{NAMESPACE} is a regular package ({namespace.__file__}), not a namespace")
    for entry in namespace.__path__:
        if Path(entry).resolve().is_relative_to(repo):
            errors.append(f"{NAMESPACE} is imported from the checkout: {entry}")

    dist_files = importlib.metadata.files(NAMESPACE) or []
    installed = {str(f) for f in dist_files if str(f).startswith(f"{NAMESPACE}/")}
    expected = tracked_files(repo)
    errors += [f"missing from wheel: {path}" for path in sorted(expected - installed)]
    errors += [f"not tracked in git but in wheel: {path}" for path in sorted(installed - expected)]

    bricks = sorted({path.split("/")[1] for path in expected if path.endswith("/__init__.py")})
    for brick in bricks:
        try:
            importlib.import_module(f"{NAMESPACE}.{brick}")
        except Exception:
            errors.append(f"import {NAMESPACE}.{brick} failed:\n{traceback.format_exc()}")

    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"OK: {len(installed)} files, {len(bricks)} bricks importable from the wheel")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))
