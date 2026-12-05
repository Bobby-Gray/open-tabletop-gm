"""Run a plugin command using the project's dedicated Python and workspace."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import paths
from python_runtime import python_info, select_python, supported

ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = {
    "core": (("yaml", "PyYAML>=6,<7"),),
    "display": (("flask", "Flask>=3,<4"), ("flask_cors", "flask-cors>=4")),
    "pdf": (("fitz", "PyMuPDF>=1.23"),),
    "docx": (("docx", "python-docx>=1,<2"),),
}


def project_path(project, *parts):
    root = project.resolve()
    path = root.joinpath(*parts)
    resolved = path.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError(f"Project installation path leaves {paths.path_text(root)}: {paths.path_text(path)}")
    return path


def environment_dir(project: Path | None = None) -> Path:
    if project is None:
        ctx = paths.project_context()
        project = ctx["project_root"] if ctx else None
    if project is not None:
        project_path(project, ".agents")
        directory = project_path(project, ".agents", "agy-gm-env")
        project_path(project, ".agents", "." + directory.name + ".lock")
        return directory
    return global_environment_dir()


def global_environment_dir():
    raw = os.environ.get("AGY_GM_DATA_OVERRIDE") or paths._custom_root_raw() or paths._default_root()
    return Path(raw).expanduser().resolve() / ".runtime" / "venv"


def interpreter(directory: Path) -> Path:
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


@contextlib.contextmanager
def file_lock(path: Path):
    """Serialize preparation and deployment. OS locks release on interruption."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if not lock.tell():
                lock.write(b"0")
                lock.flush()
            deadline = time.monotonic() + 120
            while True:
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"Timed out waiting for {path}")
                    time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _requirements(groups):
    return [pair for group in groups for pair in DEPENDENCIES[group]]


def _in_environment(info, directory):
    return bool(info and supported(info[0]) and info[3] and Path(info[3]).resolve() == directory.resolve())


def _usable(python):
    return python.is_file() and _in_environment(python_info(str(python)), python.parent.parent)


def _private_venv(directory):
    cfg = directory / "pyvenv.cfg"
    return (cfg.is_file() and not cfg.is_symlink() and not re.search(
        r"(?im)^\s*include-system-site-packages\s*=\s*true\s*$", cfg.read_text(encoding="utf-8", errors="replace")))


def ready(python: Path, group: str = "core") -> bool:
    if not _private_venv(python.parent.parent) or not _usable(python):
        return False
    packages = _requirements(dict.fromkeys(("core", group)))
    # Validate the declared version ranges, as well as imports and native extensions.
    probe = """import importlib, importlib.metadata, json, re, sys
for module, requirement in json.loads(sys.argv[1]):
    name, constraints = re.match(r'([A-Za-z0-9_-]+)(.*)', requirement).groups()
    version = tuple(map(int, re.match(r'\\d+(?:\\.\\d+)*', importlib.metadata.version(name))[0].split('.')))
    for op, value in re.findall(r'(>=|<)([0-9.]+)', constraints):
        bound = tuple(map(int, value.split('.')))
        fragment = (version + (0,) * len(bound))[:len(bound)]
        if (op == '>=' and fragment < bound) or (op == '<' and fragment >= bound):
            sys.exit(1)
    importlib.import_module(module)
"""
    try:
        return subprocess.run([str(python), "-I", "-B", "-c", probe, json.dumps(packages)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _environment_plan(directory, group, *, installer=False):
    journal = _environment_journal(directory)
    source = directory
    if journal and not (_transaction_dir(directory) / "done").exists():
        previous = _transaction_dir(directory) / "previous"
        if previous.exists() or not journal["had_environment"]:
            source = previous
    python = interpreter(source)
    cfg = source / "pyvenv.cfg"
    if directory.is_symlink() or source.is_symlink() or (source.exists() and (not source.is_dir() or
            (not cfg.is_file() and any(source.iterdir())))):
        raise ValueError(f"Unrecognized directory at the plugin environment path: {directory}")
    old = python_info(str(python)) if python.is_file() and cfg.is_file() else None
    existing = _in_environment(old, source) and _private_venv(source)
    base = old if existing and not installer else select_python()
    replace = bool(cfg.exists() and (not existing or
                   Path(base[2]).resolve() != Path(old[2]).resolve()))
    groups = list(dict.fromkeys(("core", group)))
    if replace and existing:
        groups.extend(key for key in DEPENDENCIES if key not in groups and ready(python, key))
    complete = bool(existing and not replace and ready(python, group))
    action = "reuse" if complete else "add packages" if existing and not replace else "create"
    if replace:
        action = "rebuild"
    plan = {"status": "ready" if complete and not journal else "setup_required", "group": group,
            "scope": "project" if directory.name == "agy-gm-env" else "global",
            "version": ".".join(map(str, base[0])),
            "base_python": paths.path_text(base[1] if installer or not existing else base[2]),
            "environment": paths.path_text(directory),
            "packages": [spec for _, spec in _requirements(groups)], "action": action}
    if old:
        plan["existing_version"] = ".".join(map(str, old[0]))
        plan["existing_base_python"] = paths.path_text(old[2])
    if journal:
        plan["recover_interrupted_setup"] = True
    plan["token"] = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:24]
    return plan


def _transaction_dir(directory):
    return directory.parent / ("." + directory.name + ".python-setup")


def _environment_journal(directory):
    transaction = _transaction_dir(directory)
    if not transaction.exists() and not transaction.is_symlink():
        return None
    if transaction.is_symlink() or not transaction.is_dir():
        raise ValueError(f"Unrecognized environment transaction: {transaction}")
    journal = paths.read_json(transaction / "state.json")
    if (journal.get("environment") != paths.path_text(directory)
            or not isinstance(journal.get("had_environment"), bool)
            or (transaction / "previous").is_symlink()):
        raise ValueError(f"Unrecognized environment transaction: {transaction}")
    return journal


def _recover_environment(directory):
    transaction = _transaction_dir(directory)
    journal = _environment_journal(directory)
    if not journal:
        return
    previous = transaction / "previous"
    if not (transaction / "done").is_file() and (previous.exists() or not journal["had_environment"]):
        if directory.exists():
            if directory.is_symlink():
                raise ValueError(f"Unexpected environment link: {directory}")
            shutil.rmtree(directory)
        if previous.exists():
            previous.replace(directory)
    shutil.rmtree(transaction)


def _install_packages(directory, plan):
    python = interpreter(directory)
    uv = shutil.which("uv")
    env = paths.child_env()
    # Package destinations inherited from a user's shell must not redirect this
    # install outside the environment shown in the approved plan.
    for key in ("PYTHONHOME", "PYTHONPATH", "PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER",
                "UV_TARGET", "UV_PREFIX", "UV_SYSTEM_PYTHON", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
        env.pop(key, None)
    env["UV_PYTHON_DOWNLOADS"] = "never"
    if not python.is_file():
        base = paths.filesystem_name(plan["base_python"])
        command = [uv, "venv", "--python", base, str(directory)] if uv else [base, "-I", "-m", "venv", str(directory)]
        subprocess.run(command, check=True, env=env, stdout=sys.stderr)
    if not _private_venv(directory) or not _usable(python):
        raise ValueError(f"Python is not isolated inside the approved environment: {directory}")
    if uv:
        command = [uv, "pip", "install", "--python", str(python)]
    else:
        if subprocess.run([str(python), "-I", "-m", "pip", "--version"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, env=env).returncode:
            subprocess.run([str(python), "-I", "-m", "ensurepip"], check=True, stdout=sys.stderr, env=env)
        command = [str(python), "-I", "-m", "pip", "install", "--prefix", str(directory)]
    subprocess.run(command + plan["packages"], check=True, env=env, stdout=sys.stderr)
    if not ready(python, plan["group"]):
        raise RuntimeError(f"Dependency check failed in {directory}")


class SetupRequired(Exception):
    def __init__(self, plan):
        self.plan = plan
        super().__init__(json.dumps(plan, ensure_ascii=False))


def confirm_setup(plan, *, yes=False, token=None):
    if token is not None:
        if token != plan["token"]:
            raise SetupRequired(plan)
        return
    if not yes and not sys.stdin.isatty():
        raise SetupRequired(plan)
    print(f"{plan['scope'].capitalize()} installation, {plan['action']}\n"
          f"Python {plan['version']}: {plan['base_python']}\n"
          f"Environment: {plan['environment']}\nPackages: {', '.join(plan['packages'])}", file=sys.stderr)
    if plan["action"] == "rebuild" and plan.get("existing_version"):
        print(f"Existing Python {plan['existing_version']}: {plan['existing_base_python']}", file=sys.stderr)
    if not yes:
        print("Continue? [y/N] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            raise ValueError("Installation cancelled.")


def prepare(directory: Path, group: str = "core", *, yes=False, token=None, installer=False) -> Path:
    plan = _environment_plan(directory, group, installer=installer)
    python = interpreter(directory)
    if plan["status"] == "ready" and not installer:
        return python
    confirm_setup(plan, yes=yes, token=token)
    if plan["status"] == "ready":
        return python
    with file_lock(directory.parent / ("." + directory.name + ".lock")):
        _recover_environment(directory)
        actual = _environment_plan(directory, group, installer=installer)
        if actual["status"] == "ready":
            return python
        if any(actual.get(key) != plan.get(key) for key in
               ("group", "scope", "version", "base_python", "environment", "packages", "action")):
            raise SetupRequired(actual)
        if actual["action"] == "add packages":
            _install_packages(directory, actual)
            return python
        # A venv contains absolute paths. Build at its final path and preserve the
        # previous installation until the replacement passes its dependency check.
        transaction = _transaction_dir(directory)
        with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
            staged = Path(temp) / "journal"
            staged.mkdir()
            paths.write_json(staged / "state.json", {"environment": paths.path_text(directory),
                                                     "had_environment": directory.exists()})
            staged.replace(transaction)
        try:
            if directory.exists():
                directory.replace(transaction / "previous")
            _install_packages(directory, actual)
            (transaction / "done").touch()
        finally:
            _recover_environment(directory)
    return python


def _group_for(tool, args):
    if "--help" in args or "-h" in args:
        return None
    if tool == "scripts/graph_extract_deterministic.py" or (tool == "scripts/gm_graph.py" and "extract" in args):
        return "core"
    if tool == "systems/dnd5e/build_srd.py" and not ("--status" in args or "--no-fvtt" in args):
        return "core"
    if tool == "systems/dnd5e/sync_srd.py" and "--check" not in args:
        return "core"
    if (tool == "display/gm-display-app.py"
            or (tool == "display/lifecycle.py" and not {"stop", "status"}.intersection(args))
            or (tool == "scripts/gm_display_turn.py" and args[:1] in (["start"], ["restart"]))):
        return "display"
    if tool == "scripts/import_campaign.py":
        import import_campaign
        source = Path(import_campaign.parse_args(args).filepath)
        if not source.is_file():
            return None  # Let the import command report its own file error.
        suffix = source.suffix.lower()
        if suffix == ".docx":
            return "docx"
        if suffix == ".pdf" and not shutil.which("pdftotext"):
            return "pdf"
    return None


def _setup_args(args):
    parser = argparse.ArgumentParser(prog="gm.py " + args[0])
    parser.add_argument("group", nargs="?", default="core", choices=DEPENDENCIES)
    if args[0] == "--prepare":
        consent = parser.add_mutually_exclusive_group()
        consent.add_argument("--confirm", metavar="TOKEN")
        consent.add_argument("--yes", action="store_true")
    return parser.parse_args(args[1:])


def _hook_workspace(payload: bytes) -> None:
    try:
        obj = json.loads(payload)
    except (ValueError, UnicodeError):
        return
    paths.set_hook_workspace(obj)


def main(args: list[str]) -> int:
    if args[:1] == ["--data-root"] and len(args) >= 3:
        os.environ["AGY_GM_DATA_OVERRIDE"] = str(Path(args[1]).expanduser().resolve())
        args = args[2:]
    payload = None
    if args in (["scripts/autosave_checkpoint.py"], ["scripts/autosave_checkpoint.py", "--session-start"]) and not sys.stdin.isatty():
        payload = sys.stdin.buffer.read()
        _hook_workspace(payload)
    override = os.environ.get("AGY_GM_DATA_OVERRIDE", "").strip()
    ctx = paths.project_context()
    if ctx and (override or args[:1] != ["scripts/path_config.py"]):
        paths.checked_project_data_root(ctx["project_root"], override or ctx["data_root"])
    if args == ["--python"] or args[:1] == ["--check"]:
        group = "core" if args == ["--python"] else _setup_args(args).group
        directory = environment_dir()
        plan = _environment_plan(directory, group)
        if plan["status"] != "ready":
            raise SetupRequired(plan)
        print(paths.path_text(interpreter(directory)) if args == ["--python"] else json.dumps(plan, ensure_ascii=False))
        return 0
    if args[:1] == ["--prepare"]:
        opts = _setup_args(args)
        print(paths.path_text(prepare(environment_dir(), opts.group, yes=opts.yes, token=opts.confirm)))
        return 0
    if not args:
        raise ValueError("Use gm.py [--data-root DIR] scripts/command.py [arguments]")
    rel = Path(args[0])
    if (not rel.parts or rel.parts[0] not in ("scripts", "systems", "display")
            or rel.suffix != ".py" or ".." in rel.parts):
        raise ValueError(f"Expected a plugin Python command: {args[0]}")
    script = (ROOT / rel).resolve()
    if (not script.is_relative_to(ROOT) or not script.is_file() or
            script in (Path(__file__).resolve(), ROOT / "scripts/gm.py")):
        raise ValueError(f"Unknown plugin command: {args[0]}")
    allowlist = ROOT / "release-files.txt"
    if allowlist.is_file():
        published = allowlist.read_text(encoding="utf-8").splitlines()
    else:
        published = json.loads((ROOT / "release-info.json").read_text(encoding="utf-8"))["files"]
    if rel.as_posix() not in published:
        raise ValueError(f"Command is not in the installed release: {rel}")
    directory = environment_dir()
    python = interpreter(directory)
    group = _group_for(rel.as_posix(), args[1:])
    if group:
        plan = _environment_plan(directory, group)
        if plan["status"] != "ready":
            raise SetupRequired(plan)
    elif not _usable(python):
        python = Path(select_python()[1])
    command = [str(python), "-B", str(script), *args[1:]]
    return subprocess.run(command, input=payload, env=paths.child_env()).returncode


def cli(args):
    try:
        return main(args)
    except SetupRequired as exc:
        print(exc, file=sys.stderr)
        return 3
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"gm: {exc}", file=sys.stderr)
        return 2
