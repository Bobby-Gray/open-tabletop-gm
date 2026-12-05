"""Locations and atomic publication for downloaded D&D reference data."""

from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "scripts"))
import paths


def download(url, output):
    """Fetch a public source with certificate checks on both supported transports."""
    req = urllib.request.Request(url, headers={"User-Agent": "open-tabletop-gm"})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            shutil.copyfileobj(response, output)
            expected = response.headers.get("Content-Length")
            if expected is not None and output.tell() != int(expected):
                raise OSError("truncated upstream download")
    except (OSError, HTTPException) as err:
        if isinstance(err, urllib.error.HTTPError) and err.code not in (408, 429, 500, 502, 503, 504):
            raise
        curl = shutil.which("curl")
        if not curl:
            raise OSError(f"Could not download {url}: {err}") from err
        output.seek(0)
        output.truncate()
        result = subprocess.run([curl, "--disable", "--proto", "=https", "--proto-redir", "=https",
                                 "--fail", "--location", "--silent", "--show-error", "--retry", "2",
                                 "--connect-timeout", "15", "--max-time", "180", url],
                                stdout=output, stderr=subprocess.PIPE)
        if result.returncode:
            raise OSError(f"{url}: {result.stderr.decode('utf-8', 'replace').strip()}") from err
    output.seek(0)


def github_sha(url):
    with tempfile.TemporaryFile() as response:
        download(url, response)
        data = json.load(response)
    if isinstance(data, list) and data:
        data = data[0]
    sha = data.get("sha") if isinstance(data, dict) else None
    if not isinstance(sha, str) or len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError(f"No commit SHA in {url}")
    return sha


def edition(campaign=None, override=None):
    if campaign and paths.campaign_system(campaign).lower() != "dnd5e":
        raise ValueError(f"{campaign!r} does not use D&D 5e")
    value = override or (paths.campaign_system_version(campaign, "2014") if campaign else "2014")
    if value not in ("2014", "2024"):
        raise ValueError(f"Unsupported D&D ruleset {value!r}. Choose 2014 or 2024.")
    return value


def dataset_path(ruleset, *, supplemental=False, for_write=False):
    edition(override=ruleset)
    stem = "dnd5e_supplemental" if supplemental else "dnd5e_srd"
    filename = stem + ("_2024" if ruleset == "2024" else "") + ".json"
    path = paths.system_data_path("dnd5e", ruleset, filename)
    # Installed older checkouts may already have downloaded public references.
    # Read those in place until the first refresh publishes the writable copy.
    legacy = _HERE / "data" / filename
    if not for_write and not path.is_file() and legacy.is_file():
        return legacy
    return path


def recovery_command(ruleset):
    return f'python3 -B "{_HERE.parents[1] / "scripts" / "gm.py"}" systems/dnd5e/build_srd.py --ruleset {ruleset}'


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix="." + path.name + ".", delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
