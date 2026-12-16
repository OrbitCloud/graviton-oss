"""Every copier template under templates/ must render code that imports and passes ruff.

`make component` and `make base` render these templates into the repo. Nothing else imports
them, so a template that no longer imports (pulumi-azure-native 3 dropped the `insights`
module, for one) or that ruff rejects only shows up when someone scaffolds a new brick.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

copier = pytest.importorskip("copier")
ruff_main = pytest.importorskip("ruff.__main__")

REPO_ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = REPO_ROOT / "templates"

# Answers to every question of each template, so rendering never prompts, and the modules
# the rendered template adds to the orbitcloud_graviton namespace.
TEMPLATE_ANSWERS: dict[str, dict[str, str]] = {
    "base": {"base_name": "TemplateCheck"},
    "component_class": {"component_name": "az_templatecheck", "class_name": "TemplateCheck"},
    "pulumi_project": {
        "project_name": "template-check",
        "project_description": "Rendered by the template test",
        "stack_name": "dev",
        "workload_name": "templatecheck",
        "esc_env": "templatecheck/dev",
    },
}
TEMPLATE_MODULES: dict[str, list[str]] = {
    "base": ["orbitcloud_graviton.templatecheck"],
    "component_class": ["orbitcloud_graviton.az_templatecheck.templatecheck"],
    "pulumi_project": [],
}


def test_every_template_is_rendered_by_this_test():
    templates = sorted(path.parent.name for path in TEMPLATES.glob("*/copier.yml"))

    assert templates == sorted(TEMPLATE_ANSWERS)


@pytest.mark.parametrize("template", sorted(TEMPLATE_ANSWERS))
def test_template_renders_code_that_imports_and_passes_ruff(template: str, tmp_path: Path):
    copier.run_copy(
        str(TEMPLATES / template),
        tmp_path,
        data=TEMPLATE_ANSWERS[template],
        defaults=True,
        quiet=True,
    )
    python_files = sorted(str(path) for path in tmp_path.rglob("*.py"))
    assert python_files, f"{template} rendered no Python files"

    for path in python_files:
        compile(Path(path).read_text(encoding="utf-8"), path, "exec")
    for path in tmp_path.rglob("*.yaml"):
        yaml.safe_load(path.read_text(encoding="utf-8"))

    modules = TEMPLATE_MODULES[template]
    if modules:
        # A fresh interpreter, so the rendered modules do not linger in sys.modules. The
        # rendered roots join the editable install's orbitcloud_graviton namespace package.
        roots = [str(tmp_path / root) for root in ("bases", "components")]
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(roots)}
        imported = subprocess.run(
            [
                sys.executable,
                "-c",
                "import importlib, sys\nfor name in sys.argv[1:]: importlib.import_module(name)",
                *modules,
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert imported.returncode == 0, imported.stderr

    ruff = ruff_main.find_ruff_bin()
    config = str(REPO_ROOT / "pyproject.toml")
    for command in (["check", "--no-fix"], ["format", "--check", "--diff"]):
        result = subprocess.run(
            [ruff, *command, "--config", config, *python_files],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
