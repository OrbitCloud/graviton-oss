"""Replay recorded registrations in a real Pulumi engine, to see what an update does to the
resources a stack already has: which it keeps or renames through aliases, and which it
replaces, creates or deletes.

`Recording`s from `test.resource_recorder` hold what a program registers under mocks. The
replay program registers the same names, parents and aliases. The data-bearing resources
(`LEAF_TYPES`) become dynamic resources with a random id, replaced when their recorded inputs
change; everything else becomes a component of the same type, so URNs keep their type chain.
Nothing reaches Azure and no provider plugin is needed: the engine runs with a local file
backend, a throwaway `PULUMI_HOME` and a throwaway virtualenv that sees this one's packages.

Needs the `pulumi` and `uv` executables; `available()` says whether they are on PATH.
"""

import json
import os
import shutil
import site
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from test.resource_recorder import Recording

LEAF_TYPES = frozenset(
    {
        "azure-native:app:ManagedEnvironmentsStorage",
        "azure-native:authorization:RoleAssignment",
        "azure-native:storage:BlobContainer",
        "azure-native:storage:FileServiceProperties",
        "azure-native:storage:FileShare",
        "azure-native:storage:LocalUser",
        "azure-native:storage:Queue",
        "azure-native:storage:Table",
    }
)
"""Resources whose identity the replay tracks: deleting or replacing one loses data or
access in Azure."""

CHANGES = ("create", "delete", "replace", "create-replacement", "delete-replaced", "update")

PROGRAM = """
import json
import types
import uuid
from pathlib import Path

import pulumi
from pulumi import dynamic


class Leaf(dynamic.ResourceProvider):
    serialize_as_secret_always = False

    def create(self, props):
        return dynamic.CreateResult(id_=uuid.uuid4().hex, outs=props)

    def diff(self, _id, olds, news):
        changed = olds.get("inputs") != news.get("inputs")
        return dynamic.DiffResult(changes=changed, replaces=["inputs"] if changed else [])

    def delete(self, _id, _props):
        pass


classes = {}


def leaf_class(type_):
    if type_ not in classes:
        _, module, name = type_.split(":")
        classes[type_] = types.new_class(
            name, (dynamic.Resource,), {"module": module, "name": name}
        )
    return classes[type_]


resources = {}
pending = json.loads(Path("phase.json").read_text())
while pending:
    ready = [r for r in pending if not r["parent"] or r["parent"] not in {
        p["urn"] for p in pending
    }]
    if not ready:
        raise RuntimeError(f"Parents never registered: {pending}")
    for r in ready:
        opts = pulumi.ResourceOptions(
            parent=resources.get(r["parent"]),
            aliases=[pulumi.Alias(name=alias) for alias in r["aliases"]] or None,
            delete_before_replace=r["delete_before_replace"] or None,
        )
        if r["leaf"]:
            resource = leaf_class(r["type"])(Leaf(), r["name"], {"inputs": r["inputs"]}, opts)
        else:
            resource = pulumi.ComponentResource(r["type"], r["name"], None, opts)
        resources[r["urn"]] = resource
    pending = [r for r in pending if r not in ready]
"""


def available() -> bool:
    return bool(shutil.which("pulumi") and shutil.which("uv"))


def phase(recording: Recording) -> list[dict[str, Any]]:
    """What the replay program registers for `recording`."""
    return [
        {
            "type": r.type,
            "name": r.name,
            "urn": r.urn,
            "parent": r.parent,
            "aliases": list(r.aliases),
            "leaf": r.type in LEAF_TYPES,
            "inputs": json.dumps(r.inputs, sort_keys=True),
            "delete_before_replace": bool(r.options.get("deleteBeforeReplace")),
        }
        for r in recording.registrations
    ]


@dataclass
class Update:
    """The outcome of one `pulumi up` or `pulumi preview`."""

    ok: bool
    output: str
    """The engine's diagnostics, or its output when it failed."""
    ops: dict[str, str] = field(default_factory=dict)
    """Leaf URN (`{type}::{name}`) -> step: same, create, delete, replace, update, ..."""

    def count(self, op: str) -> int:
        return Counter(self.ops.values())[op]

    def changed(self) -> dict[str, str]:
        """The leaves the update creates, deletes, replaces or updates."""
        return {urn: op for urn, op in self.ops.items() if op in CHANGES}


class LocalEngine:
    """A Pulumi project in `root` with a file backend, replaying recorded phases."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.project = root / "project"
        self.project.mkdir(parents=True)
        (root / "state").mkdir()
        venv = root / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
        (self._site_packages(venv) / "graviton_engine.pth").write_text(
            "".join(f"import site; site.addsitedir({path!r})\n" for path in site.getsitepackages())
        )
        (self.project / "Pulumi.yaml").write_text(
            "name: replay\n"
            "runtime:\n"
            "  name: python\n"
            "  options:\n"
            "    toolchain: uv\n"
            f"    virtualenv: {venv}\n"
        )
        (self.project / "pyproject.toml").write_text(
            '[project]\nname = "replay"\nversion = "0"\nrequires-python = ">=3.10"\n'
        )
        (self.project / "__main__.py").write_text(PROGRAM)
        environ = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("PULUMI_", "UV_")) and key != "VIRTUAL_ENV"
        }
        self.env = {
            **environ,
            "PULUMI_HOME": str(root / "home"),
            "PULUMI_BACKEND_URL": (root / "state").as_uri(),
            "PULUMI_CONFIG_PASSPHRASE": "replay",
            "PULUMI_SKIP_UPDATE_CHECK": "true",
            "PULUMI_DISABLE_AUTOMATIC_PLUGIN_ACQUISITION": "true",
            "UV_OFFLINE": "1",
        }
        self._pulumi("stack", "init", "replay")

    @staticmethod
    def _site_packages(venv: Path) -> Path:
        (path,) = venv.glob("lib/python*/site-packages")
        return path

    def _pulumi(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["pulumi", *args, "--non-interactive", "--color", "never"],
            cwd=self.project,
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    @staticmethod
    def _record_step(ops: dict[str, str], urn: str, op: str) -> None:
        """Keep the step of a leaf (`{azure type}::{name}`). A replacement also emits
        create-replacement and delete-replaced steps; keep it as replace."""
        _, _, chain, name = urn.split("::", 3)
        type_ = chain.rsplit("$", 1)[-1]
        if type_.startswith("pulumi-python:dynamic/"):
            module, kind = type_.split("/", 1)[1].split(":")
            key = f"azure-native:{module}:{kind}::{name}"
            if ops.get(key) != "replace":
                ops[key] = op

    def _run(self, recording: Recording, *args: str) -> Update:
        (self.project / "phase.json").write_text(json.dumps(phase(recording)))
        result = self._pulumi(*args, "--json", "--stack", "replay")
        ops: dict[str, str] = {}
        messages: list[str] = []
        if args[0] == "preview":
            document = json.loads(result.stdout) if result.stdout.startswith("{") else {}
            for step in document.get("steps", []):
                self._record_step(ops, step["urn"], step["op"])
            messages = [d.get("message", "") for d in document.get("diagnostics", [])]
        else:
            for line in result.stdout.splitlines():
                event = json.loads(line) if line.startswith("{") else {}
                metadata = (event.get("resourcePreEvent") or {}).get("metadata") or {}
                if metadata:
                    self._record_step(ops, metadata["urn"], metadata["op"])
                diagnostic = event.get("diagnosticEvent") or {}
                if diagnostic.get("severity") in ("error", "warning", "info#err"):
                    messages.append(diagnostic.get("message", ""))
        ok = result.returncode == 0
        output = "".join(messages) + ("" if ok else result.stderr)
        return Update(ok=ok, output=output, ops=ops)

    def up(self, recording: Recording) -> Update:
        return self._run(recording, "up", "--yes", "--skip-preview")

    def preview(self, recording: Recording) -> Update:
        return self._run(recording, "preview")

    def leaf_ids(self) -> dict[tuple[str, str], str]:
        """`(type, recorded inputs)` -> id of every leaf in the state. The inputs stand for
        the Azure resource (account and child name, role scope and principal, ...)."""
        result = self._pulumi("stack", "export", "--stack", "replay")
        state = json.loads(result.stdout)
        ids: dict[tuple[str, str], str] = {}
        for resource in state["deployment"].get("resources", []):
            type_ = resource["type"]
            if type_.startswith("pulumi-python:dynamic/"):
                module, kind = type_.split("/", 1)[1].split(":")
                key = (f"azure-native:{module}:{kind}", resource["inputs"]["inputs"])
                assert key not in ids, key
                ids[key] = resource["id"]
        return ids
