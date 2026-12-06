"""Ingress web UI + polling thread."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import discovery
import guard as guard_mod
from guard import Guard
from sdk import SDK, MAIN_LIB, SdkError

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PORT", "8099"))
# Behind HA ingress only the Supervisor gateway may talk to us.
INGRESS_ONLY = os.environ.get("INGRESS_ONLY", "1") == "1"
ALLOWED = {"172.30.32.2", "127.0.0.1", "::1"}

G = Guard()
SCAN_LOCK = threading.Lock()


def state():
    SDK.load(guard_mod.SDK_ROOT)
    return {"sdk": {"ok": bool(SDK.lib), "dir": SDK.dir, "error": SDK.error,
                    "lib": MAIN_LIB, "root": guard_mod.SDK_ROOT},
            "cameras": G.snapshot(), "events": list(G.events), "options": G.opts,
            "monitoring": G.monitoring}


class Handler(BaseHTTPRequestHandler):
    server_version = "EzvizGuard"

    def log_message(self, *a):  # keep passwords/paths out of logs
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self):
        if INGRESS_ONLY and self.client_address[0] not in ALLOWED:
            self._send(403, {"error": "forbidden"})
            return False
        return True

    def do_GET(self):
        if not self._allowed():
            return
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self._send(200, state())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed():
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        path = self.path.split("?")[0]
        try:
            if path == "/api/scan":
                if not SCAN_LOCK.acquire(blocking=False):
                    return self._send(409, {"error": "a scan is already running"})
                try:
                    devices = discovery.discover()
                finally:
                    SCAN_LOCK.release()
                G.merge_discovered(devices)
                return self._send(200, {"found": len(devices), **state()})
            if path == "/api/monitoring":
                G.set_monitoring(req.get("enabled"))
                return self._send(200, state())
            if path == "/api/add":
                msg = G.add_by_ip(str(req.get("ip", "")))
                return self._send(200, {"ok": True, "message": msg, **state()})
            cid = req.get("id")
            if cid not in G.cams:
                return self._send(404, {"error": "unknown camera"})
            if path == "/api/camera":
                G.update(cid, req.get("name"), req.get("password"), req.get("enabled"))
                return self._send(200, state())
            if path == "/api/camera/off":
                msg = G.rtsp_off_test(cid)
                return self._send(200, {"ok": True, "message": msg, **state()})
            if path == "/api/camera/remove":
                G.remove(cid)
                return self._send(200, state())
            if path == "/api/camera/test":
                G.test(cid)
                return self._send(200, {"ok": True, "message": "Login OK", **state()})
            if path == "/api/camera/fix":
                G.fix_now(cid)
                return self._send(200, {"ok": True, "message": "Done - see the log", **state()})
        except SdkError as e:
            return self._send(200, {"ok": False, "message": str(e), **state()})
        self._send(404, {"error": "not found"})


def main():
    threading.Thread(target=G.run, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Ezviz RTSP Guard listening on :{PORT} (ingress only: {INGRESS_ONLY})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
