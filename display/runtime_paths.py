"""Project-scoped display files and the endpoint bound by this instance."""
import hashlib
import json
import os
import pathlib
import ssl
import sys
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from paths import runtime_dir


def rt(name):
    return str(runtime_dir() / name)


RT = str(runtime_dir())


def workspace_key():
    return hashlib.sha256(os.fsencode(runtime_dir().resolve())).hexdigest()


def instance():
    try:
        data = json.loads(pathlib.Path(rt("display-instance.json")).read_text(encoding="utf-8"))
        if (data.get("workspace") == workspace_key() and data.get("scheme") in ("http", "https")
                and isinstance(data.get("port"), int) and 0 < data["port"] <= 65535):
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def url(data):
    return f"{data['scheme']}://127.0.0.1:{data['port']}"


def local_request(data, route, *, payload=None, headers=None, timeout=2):
    auth = {"X-GM-Instance": data["id"], **(headers or {})}
    if payload is not None:
        auth["Content-Type"] = "application/json"
    request = urllib.request.Request(url(data) + route, data=payload, headers=auth)
    context = ssl._create_unverified_context() if data["scheme"] == "https" else None
    with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
        return response.read()


def alive(data):
    try:
        return bool(data) and local_request(data, "/_instance", timeout=1).decode() == data["id"]
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return False


def client_connection():
    """Pin both the URL and ID so port reuse cannot redirect an in-flight client."""
    data = instance()
    return (url(data), data["id"]) if alive(data) else ("http://127.0.0.1:0", "offline")
