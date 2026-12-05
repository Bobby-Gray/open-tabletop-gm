#!/usr/bin/env python3
"""Start, inspect or stop only this project's display server."""
import argparse
import http.server
import json
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
from runtime_paths import alive, instance, local_request, rt, url, workspace_key

HERE = pathlib.Path(__file__).parent
MARKER = "display-instance.json"


from gm import file_lock


def _print_status(data):
    print(f"Display running at {url(data)} (PID {data['pid']})")
    if data.get("lan_ip"):
        print(f"LAN: {data['scheme']}://{data['lan_ip']}:{data['port']}")
    if data.get("cert_port"):
        print(f"Install the public certificate from http://{data['lan_ip']}:{data['cert_port']}/cert.pem")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "restart", "stop", "status"], default="start", nargs="?")
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--tls", action="store_true")
    args = parser.parse_args(argv)
    if args.tls and not args.lan:
        parser.error("--tls requires --lan")
    with file_lock(pathlib.Path(rt("display.lock"))):
        data = instance()
        running = alive(data)
        if args.action == "status":
            if running:
                _print_status(data)
            else:
                print("Display stopped")
            return 0
        if running and args.action in ("stop", "restart"):
            local_request(data, "/_instance/stop", payload=b"{}", headers={"X-GM-Control": data["control"]})
            for _ in range(40):
                if not alive(data):
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Display did not stop")
            running = False
        if args.action == "stop":
            print("Display stopped")
            return 0
        if running:
            if data["lan"] != args.lan or (data["scheme"] == "https") != args.tls:
                print("Use restart with the requested LAN/TLS flags to change display mode.", file=sys.stderr)
                return 1
            _print_status(data)
            return 0
        from paths import child_env
        env = child_env()
        run_id = secrets.token_hex(16)
        env["AGY_GM_DISPLAY_INSTANCE"] = run_id
        command = [sys.executable, "-B", str(HERE / "gm-display-app.py")]
        if args.lan:
            command.append("--lan")
        if args.tls:
            command.append("--tls")
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS} if os.name == "nt" else {"start_new_session": True}
        with open(rt("app.log"), "ab") as log:
            proc = subprocess.Popen(command, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, **options)
        for _ in range(150):
            data = instance()
            if data.get("id") == run_id and alive(data):
                _print_status(data)
                return 0
            if proc.poll() is not None:
                break
            time.sleep(.1)
        if proc.poll() is None:
            proc.terminate()  # this is the child we just spawned, not a PID from disk
            proc.wait(timeout=5)
        print(f"Display startup failed. See {rt('app.log')}", file=sys.stderr)
        return 1


def serve(app, lan, tls):
    from werkzeug.serving import make_server
    from setup_tls import _generate_cert, _lan_ip
    from flask import request
    run_id = os.environ.get("AGY_GM_DISPLAY_INSTANCE") or secrets.token_hex(16)
    control = secrets.token_hex(32)
    lan_ip = (_lan_ip() or "127.0.0.1") if lan else ""
    host = "0.0.0.0" if lan else "127.0.0.1"
    cert_server = None
    ssl_context = None
    if tls:
        if not lan:
            raise ValueError("--tls requires --lan")
        cert, key = rt("cert.pem"), rt("key.pem")
        if not (os.path.isfile(cert) and os.path.isfile(key)):
            _generate_cert(lan_ip)
        ssl_context = (cert, key)
        # Only the public certificate is served. Both ports are assigned by the OS.
        class PublicCertificate(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/cert.pem":
                    self.send_error(404)
                    return
                body = pathlib.Path(cert).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-x509-ca-cert")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        cert_server = http.server.ThreadingHTTPServer((host, 0), PublicCertificate)
    server = make_server(host, 0, app, threaded=True, ssl_context=ssl_context)

    @app.before_request
    def check_instance():
        expected = request.headers.get("X-GM-Instance")
        if expected and expected != run_id:
            return "Wrong display instance", 409

    @app.get("/_instance")
    def identity():
        return run_id

    @app.post("/_instance/stop")
    def stop():
        if request.remote_addr != "127.0.0.1" or not secrets.compare_digest(request.headers.get("X-GM-Control", ""), control):
            return "Forbidden", 403
        threading.Thread(target=server.shutdown, daemon=True).start()
        return "", 204

    data = {"id": run_id, "control": control, "workspace": workspace_key(), "pid": os.getpid(),
            "python": sys.executable, "port": server.server_port, "scheme": "https" if tls else "http",
            "lan": lan, "lan_ip": lan_ip, "cert_port": cert_server.server_port if cert_server else None}
    marker = pathlib.Path(rt(MARKER))
    with tempfile.NamedTemporaryFile("w", dir=marker.parent, delete=False, encoding="utf-8") as temp:
        json.dump(data, temp)
    os.replace(temp.name, marker)
    try:
        if cert_server:
            threading.Thread(target=cert_server.serve_forever, daemon=True).start()
        server.serve_forever()
    finally:
        server.server_close()
        if cert_server:
            cert_server.shutdown()
            cert_server.server_close()
        if instance().get("id") == run_id:
            marker.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
