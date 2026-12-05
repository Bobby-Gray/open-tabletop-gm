"""Find an installed Python for the launcher, including when started by an older Python 3."""
import json
import locale
import os
import re
import shutil
import subprocess
import sys

MIN_VERSION = (3, 10)
REQUIREMENT = ">=3.10,<4"
PROBE = (
    "import json, os, sys; print(json.dumps([list(sys.version_info[:3]), "
    "os.path.abspath(sys.executable), os.path.abspath(getattr(sys,'_base_executable',None) "
    "or sys.executable), sys.prefix if sys.prefix != getattr(sys,'base_prefix',sys.prefix) else None]))"
)


def supported(version):
    return MIN_VERSION <= tuple(version) < (4,)


def _output(command):
    try:
        env = None
        if os.name == "nt":
            env = dict(os.environ, PYTHON_MANAGER_AUTOMATIC_INSTALL="false")
            env.pop("PYLAUNCHER_ALLOW_INSTALL", None)
            env.pop("PYLAUNCHER_ALWAYS_INSTALL", None)
        out = subprocess.check_output(command, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                      timeout=8, env=env)
        # uv prints UTF-8. The legacy Windows py launcher can use the active code page.
        for encoding in ("utf-8-sig", locale.getpreferredencoding(False)):
            try:
                return out.decode(encoding).strip()
            except UnicodeDecodeError:
                continue
        return os.fsdecode(out).strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return ""


def python_info(executable):
    if os.path.abspath(executable) == os.path.abspath(sys.executable):
        return (tuple(sys.version_info[:3]), sys.executable,
                getattr(sys, "_base_executable", None) or sys.executable,
                sys.prefix if sys.prefix != sys.base_prefix else None)
    try:
        version, path, base, venv = json.loads(_output([executable, "-I", "-B", "-c", PROBE]))
        return tuple(version), path, base, venv
    except (ValueError, TypeError, OSError):
        return None


def _other_pythons():
    uv = shutil.which("uv")
    if uv:
        local = _output([uv, "python", "find", "--no-project", "--managed-python", "--offline",
                         "--no-python-downloads", "--no-cache", REQUIREMENT])
        if local:
            yield local
    if os.name == "nt" and shutil.which("py"):
        for line in _output(["py", "-0p"]).splitlines():
            match = re.search(r"((?:[a-zA-Z]:[\\/]|\\\\).+?\.exe)\s*$", line, re.I)
            if match:
                yield match.group(1)
    # A versioned executable may coexist with an older unversioned default.
    for directory in os.get_exec_path():
        if not directory:
            continue
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in sorted(names, reverse=True):
            if re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", name, re.I):
                candidate = os.path.join(directory, name)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    yield candidate


def select_python():
    current = python_info(sys.executable)
    if supported(current[0]):
        return current
    found = [current]
    seen = {os.path.normcase(os.path.realpath(sys.executable))}
    for candidate in _other_pythons():
        key = os.path.normcase(os.path.realpath(candidate))
        if key in seen:
            continue
        seen.add(key)
        info = python_info(candidate)
        if info:
            if supported(info[0]):
                return info
            if info not in found:
                found.append(info)
    detected = ", ".join("{} ({})".format(".".join(map(str, item[0])), item[1]) for item in found)
    raise RuntimeError("Python 3.10 or later in the 3.x series is required. Found {}. "
                       "Install Python 3.13.x, then retry the same command.".format(detected))


def bootstrap(quiet_hook=False):
    """Run the same entry point on a compatible interpreter before importing game modules."""
    if supported(sys.version_info[:3]):
        return
    try:
        executable = select_python()[1]
        os.execv(executable, [executable, "-B", os.path.abspath(sys.argv[0])] + sys.argv[1:])
    except (OSError, RuntimeError) as exc:
        if quiet_hook:
            print("{}" if sys.argv[-1] == "--session-start" else '{"decision":"stop"}')
            sys.exit(0)
        sys.exit(str(exc))
