"""Run a plugin command using the project's dedicated Python and workspace."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import paths

ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = {
    "core": (("yaml", "PyYAML>=6,<7"),),
    "display": (("flask", "Flask>=3,<4"), ("flask_cors", "flask-cors>=4")),
    "pdf": (("fitz", "PyMuPDF>=1.23"),),
}


def environment_dir(project: Path | None = None) -> Path:
    if project is None:
        ctx = paths.project_context()
        project = ctx["project_root"] if ctx else None
    if project is not None:
        return project / ".agents" / "agy-gm-env"
    return paths._root() / ".runtime" / "venv"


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


def ready(python: Path, group: str = "core") -> bool:
    if not python.is_file():
        return False
    modules = [mod for mod, _ in DEPENDENCIES["core"]]
    if group != "core":
        modules.extend(mod for mod, _ in DEPENDENCIES[group])
    try:
        result = subprocess.run([str(python), "-I", "-B", "-c", "import " + ", ".join(modules)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return result.returncode == 0


def prepare(directory: Path, group: str = "core") -> Path:
    python = interpreter(directory)
    if ready(python, group):
        return python
    with file_lock(directory.parent / ("." + directory.name + ".lock")):
        if ready(python, group):
            return python
        uv = shutil.which("uv")
        env = paths.child_env()
        if not (directory / "pyvenv.cfg").exists() and directory.exists() and any(directory.iterdir()):
            raise RuntimeError(f"Unrecognized directory at the plugin environment path: {directory}")
        if not python.is_file() or not (directory / "pyvenv.cfg").is_file():
            if uv:
                command = [uv, "venv", "--allow-existing", "--python", sys.executable, str(directory)]
            else:
                command = [sys.executable, "-m", "venv", str(directory)]
            subprocess.run(command, check=True, env=env, stdout=sys.stderr)
        requirements = list(DEPENDENCIES["core"])
        if group != "core":
            requirements.extend(DEPENDENCIES[group])
        if uv:
            command = [uv, "pip", "install", "--python", str(python)]
        else:
            # A dedicated environment previously made by uv may not have pip.
            if subprocess.run([str(python), "-m", "pip", "--version"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                subprocess.run([str(python), "-m", "ensurepip"], check=True, stdout=sys.stderr)
            command = [str(python), "-m", "pip", "install"]
        subprocess.run(command + [package for _, package in requirements], check=True,
                       env=env, stdout=sys.stderr)
        if not ready(python, group):
            raise RuntimeError(f"Dependency check failed in {directory}")
    return python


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
    if args == ["--python"] or args[:1] == ["--prepare"]:
        group = args[1] if len(args) == 2 else "core"
        if len(args) > 2 or group not in DEPENDENCIES:
            raise ValueError("Use --prepare [core|display|pdf]")
        print(paths.path_text(prepare(environment_dir(), group)))
        return 0
    if not args:
        raise ValueError("Use gm.py [--data-root DIR] scripts/command.py [arguments]")
    rel = Path(args[0])
    if (not rel.parts or rel.parts[0] not in ("scripts", "systems", "display")
            or rel.suffix != ".py" or ".." in rel.parts):
        raise ValueError(f"Expected a plugin Python command: {args[0]}")
    script = (ROOT / rel).resolve()
    if not script.is_relative_to(ROOT) or not script.is_file() or script == Path(__file__).resolve():
        raise ValueError(f"Unknown plugin command: {args[0]}")
    allowlist = ROOT / "release-files.txt"
    if allowlist.is_file():
        published = allowlist.read_text(encoding="utf-8").splitlines()
    else:
        published = json.loads((ROOT / "release-info.json").read_text(encoding="utf-8"))["files"]
    if rel.as_posix() not in published:
        raise ValueError(f"Command is not in the installed release: {rel}")
    payload = None
    if rel.as_posix() == "scripts/autosave_checkpoint.py" and not sys.stdin.isatty() and (
        len(args) == 1 or args[1:] == ["--session-start"]
    ):
        payload = sys.stdin.buffer.read()
        _hook_workspace(payload)
    directory = environment_dir()
    python = interpreter(directory)
    if rel.as_posix() == "scripts/gm_graph.py" and "extract" in args:
        python = prepare(directory)
    elif rel.as_posix() == "display/lifecycle.py" and (
        len(args) == 1 or any(action in args[1:] for action in ("start", "restart"))
    ):
        python = prepare(directory, "display")
    elif not python.is_file():
        # Raw native installs prepare dependencies on first use. Ordinary chat hooks
        # and local calculations can run immediately with the standard library.
        python = Path(sys.executable)
    command = [str(python), "-B", str(script), *args[1:]]
    return subprocess.run(command, input=payload, env=paths.child_env()).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"gm: {exc}", file=sys.stderr)
        raise SystemExit(2)
