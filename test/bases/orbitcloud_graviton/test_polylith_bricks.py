"""pyproject.toml must list every brick in [tool.polylith.bricks].

hatchling packages both namespace roots whole, so the wheel needs no brick list. The Polylith
CLI (poly info, poly libs, poly check, poly sync) does: for a hatch project it reads the bricks
only from [tool.polylith.bricks]. A brick missing there is invisible to it, and poly check
passes without checking it.

After adding a brick, run `uvx --from polylith-cli poly sync` to add it to the table. Remove the
entry of a deleted brick by hand.
"""

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
NAMESPACE = "orbitcloud_graviton"
BRICK_ROOTS = ("bases", "components")


def brick_entries() -> dict[str, str]:
    """The [tool.polylith.bricks] entry of every brick directory, as poly sync writes it."""
    return {
        f"{root}/{NAMESPACE}/{init.parent.name}": f"{NAMESPACE}/{init.parent.name}"
        for root in BRICK_ROOTS
        for init in (REPO_ROOT / root / NAMESPACE).glob("*/__init__.py")
    }


def test_polylith_bricks_match_brick_directories():
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    listed = pyproject.get("tool", {}).get("polylith", {}).get("bricks", {})
    expected = brick_entries()

    assert expected, f"no bricks found under {REPO_ROOT}"
    assert listed == expected, (
        "[tool.polylith.bricks] in pyproject.toml does not match the brick directories: run "
        "`uvx --from polylith-cli poly sync` to add new bricks, and remove deleted ones by hand"
    )
