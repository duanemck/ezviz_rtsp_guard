"""Camera store + polling loop."""
import collections
import ipaddress
import json
import os
import socket
import threading
import time
import urllib.request

from sdk import SDK, SdkError

DATA_DIR = os.environ.get("EZVIZ_DATA_DIR", "/data")
SDK_ROOT = os.environ.get("EZVIZ_SDK_DIR", "/config/sdk")
STORE = os.path.join(DATA_DIR, "cameras.json")
SETTINGS = os.path.join(DATA_DIR, "settings.json")
USER = "admin"
FIX_COOLDOWN = 120  # seconds between fix attempts on one camera


def load_options():
    opts = {"poll_interval": 60, "misses_before_fix": 3, "notify": True}
    try:
        with open(os.path.join(DATA_DIR, "options.json")) as f:
            opts.update(json.load(f))
    except (OSError, ValueError):
        pass
    return opts


def port_open(ip, port, timeout=3):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


class Guard:
    def __init__(self):
        self.lock = threading.RLock()
        self.cams = {}  # id -> dict
        self.events = collections.deque(maxlen=200)
        self.opts = load_options()
        self.monitoring = True  # master switch; on by default
        self._load()
        self._wake = threading.Event()

    # -- persistence --------------------------------------------------------------
    def _load(self):
        try:
            with open(STORE) as f:
                self.cams = json.load(f)
        except (OSError, ValueError):
            self.cams = {}
        for c in self.cams.values():  # runtime fields never persisted
            c.update(rtsp=None, misses=0, next_fix=0, checked=None)
        try:
            with open(SETTINGS) as f:
                self.monitoring = bool(json.load(f).get("monitoring", True))
        except (OSError, ValueError):
            self.monitoring = True

    def set_monitoring(self, on):
        with self.lock:
            on = bool(on)
            if on != self.monitoring:
                self.log("info", "monitoring resumed for all cameras" if on
                         else "monitoring paused for all cameras - nothing will be fixed")
            self.monitoring = on
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(SETTINGS, "w") as f:
                json.dump({"monitoring": on}, f)
        self._wake.set()

    def _save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        keep = ("id", "ip", "name", "model", "serial", "password", "enabled",
                "sdk_port", "bad_password", "fixes", "last_fix")
        data = {k: {f: c.get(f) for f in keep} for k, c in self.cams.items()}
        tmp = STORE + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, STORE)

    def log(self, level, msg, cam=None):
        self.events.appendleft({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "level": level,
                                "cam": (cam or {}).get("name") or (cam or {}).get("ip", ""),
                                "msg": msg})
        print(f"[{level}] {(cam or {}).get('ip', '')} {msg}", flush=True)

    # -- views --------------------------------------------------------------------
    def public(self, c):
        d = {k: c.get(k) for k in ("id", "ip", "name", "model", "serial", "enabled", "sdk_port",
                                    "bad_password", "fixes", "last_fix", "rtsp", "checked")}
        d["has_password"] = bool(c.get("password"))
        return d

    def snapshot(self):
        with self.lock:
            return [self.public(c) for c in sorted(
                self.cams.values(), key=lambda c: tuple(int(p) for p in c["ip"].split(".")))]

    # -- editing ------------------------------------------------------------------
    def merge_discovered(self, devices):
        """Add new cameras (disabled until a password is set); follow IP changes by serial."""
        with self.lock:
            for d in devices:
                key = d["serial"] or d["ip"]
                existing = next((c for c in self.cams.values()
                                 if (d["serial"] and c.get("serial") == d["serial"])
                                 or c["ip"] == d["ip"]), None)
                if existing:
                    if existing["ip"] != d["ip"]:
                        self.log("info", f"camera moved {existing['ip']} -> {d['ip']}", existing)
                        existing["ip"] = d["ip"]
                    for f in ("model", "serial"):
                        existing[f] = existing.get(f) or d[f]
                    continue
                # monitored by default; it only actually starts once a password is saved
                self.cams[key] = {"id": key, "ip": d["ip"], "name": "", "model": d["model"],
                                  "serial": d["serial"], "password": "", "enabled": True,
                                  "sdk_port": d["sdk_port"], "bad_password": False, "fixes": 0,
                                  "last_fix": None, "rtsp": None, "misses": 0, "next_fix": 0,
                                  "checked": None}
            self._save()

    def add_by_ip(self, ip):
        """Manually add a camera (e.g. on another VLAN). Returns a human message.
        Added even if it doesn't answer right now - it may simply be powered off."""
        import discovery
        try:
            addr = ipaddress.ip_address(ip.strip())
        except ValueError:
            raise SdkError("that is not a valid IPv4 address")
        if addr.version != 4 or not (addr.is_private or addr.is_link_local) \
                or addr.is_loopback or addr.is_multicast or addr.is_unspecified:
            raise SdkError("enter the camera's local (private) IPv4 address, e.g. 192.168.1.50")
        ip = str(addr)
        with self.lock:
            if any(c["ip"] == ip for c in self.cams.values()):
                raise SdkError(f"{ip} is already in the list")
        # Unicast SADP rarely gets an answer; a short multicast scan finds same-subnet cameras.
        info = discovery.probe_ip(ip, timeout=1.0) or discovery.sadp_scan(3.0).get(ip)
        if info:
            info["source"] = "manual"
        reachable = bool(info) or port_open(ip, 8000, timeout=2)
        if not info:
            info = {"ip": ip, "model": "", "serial": "", "mac": "", "sdk_port": 8000,
                    "activated": "", "source": "manual"}
        self.merge_discovered([info])
        self.log("info", "added manually" + ("" if reachable else " (not answering right now)"),
                 {"ip": ip})
        return (f"Added {ip}." if reachable else
                f"Added {ip}, but it isn't answering on port 8000 right now - check the address "
                "or that the camera is on. It will be monitored once it is.")

    def update(self, cid, name=None, password=None, enabled=None):
        with self.lock:
            c = self.cams[cid]
            if name is not None:
                c["name"] = name.strip()[:60]
            if password:  # write-only; empty means "keep"
                c["password"] = password
                c["bad_password"] = False
                c["next_fix"] = 0
            if enabled is not None:
                c["enabled"] = bool(enabled)
            self._save()
        self._wake.set()

    def remove(self, cid):
        with self.lock:
            self.cams.pop(cid, None)
            self._save()

    # -- actions ------------------------------------------------------------------
    def _need_sdk(self):
        if not SDK.load(SDK_ROOT):
            raise SdkError(SDK.error)

    def test(self, cid):
        with self.lock:
            c = self.cams[cid]
        if not c.get("password"):
            raise SdkError("enter the camera's password first")
        self._need_sdk()
        try:
            SDK.test_login(c["ip"], USER, c["password"], c.get("sdk_port") or 8000)
        except SdkError as e:
            if e.code == 1:
                c["bad_password"] = True
            raise
        c["bad_password"] = False
        self.log("info", "login test OK", c)

    def fix(self, c, manual=False):
        self._need_sdk()
        try:
            res = SDK.enable_rtsp(c["ip"], USER, c["password"], c.get("sdk_port") or 8000)
        except SdkError as e:
            if e.code == 1:
                c["bad_password"] = True
                self.log("error", "wrong password - auto-fix paused until you re-enter it", c)
            raise
        c["bad_password"] = False
        if res == "already":
            self.log("info", "RTSP was already on in the camera's settings", c)
            return
        time.sleep(5)
        ok = port_open(c["ip"], 554)
        c["rtsp"] = ok
        c["fixes"] = c.get("fixes", 0) + 1
        c["last_fix"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log("fixed" if ok else "error",
                 "RTSP was off - switched it on" + ("" if ok else ", but port 554 is still closed"), c)
        self._notify(c, ok)
        with self.lock:
            self._save()

    def _notify(self, c, ok):
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not (token and self.opts.get("notify")):
            return
        body = json.dumps({"title": "Ezviz RTSP re-enabled" if ok else "Ezviz RTSP fix failed",
                           "message": f"{c.get('name') or c['ip']} ({c['ip']}): RTSP was off and "
                                      + ("has been switched back on." if ok else
                                         "port 554 is still closed after the fix."),
                           "notification_id": "ezviz_rtsp_" + c["id"]}).encode()
        req = urllib.request.Request(
            "http://supervisor/core/api/services/persistent_notification/create", body,
            {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:  # notification is best-effort
            print("notify failed:", e, flush=True)

    def rtsp_off_test(self, cid):
        """Deliberately switch RTSP off so the guard's recovery can be watched."""
        with self.lock:
            c = self.cams[cid]
        if not c.get("password"):
            raise SdkError("enter the camera's password first")
        self._need_sdk()
        try:
            res = SDK.set_rtsp(c["ip"], USER, c["password"], False, c.get("sdk_port") or 8000)
        except SdkError as e:
            if e.code == 1:
                c["bad_password"] = True
            raise
        c["bad_password"] = False
        time.sleep(3)
        c["rtsp"] = port_open(c["ip"], 554)
        self.log("warn", "TEST: RTSP was already off" if res == "already"
                 else "TEST: RTSP switched OFF on purpose", c)
        self._wake.set()
        if not (self.monitoring and c.get("enabled")):
            return "RTSP is off. Monitoring is paused for this camera, so it will stay off until you click “Enable RTSP now”."
        return "RTSP is off. Watch the Activity list: the guard should switch it back on within a few minutes."

    def fix_now(self, cid):
        with self.lock:
            c = self.cams[cid]
        if not c.get("password"):
            raise SdkError("enter the camera's password first")
        self.fix(c, manual=True)

    # -- polling ------------------------------------------------------------------
    def check(self, c):
        was = c.get("rtsp")
        up = port_open(c["ip"], 554)
        c["rtsp"], c["checked"] = up, time.strftime("%H:%M:%S")
        if not self.monitoring:  # paused: keep showing status, never act
            c["misses"] = 0
            return
        if up:
            if was is False:
                self.log("info", "RTSP is up", c)
            c["misses"] = 0
            return
        c["misses"] = c.get("misses", 0) + 1
        if was is not False:
            self.log("warn", "RTSP port 554 is closed", c)
        if c["misses"] < self.opts["misses_before_fix"]:
            return
        if c.get("bad_password") or not c.get("password"):
            return  # never hammer a camera with a wrong password: it can lock the account
        if time.time() < c.get("next_fix", 0):
            return
        if not port_open(c["ip"], c.get("sdk_port") or 8000):
            return  # camera still booting or offline
        try:
            self.fix(c)
            c["fail_streak"] = 0
            c["next_fix"] = time.time() + FIX_COOLDOWN
        except SdkError as e:
            c["fail_streak"] = c.get("fail_streak", 0) + 1
            c["next_fix"] = time.time() + min(FIX_COOLDOWN * 2 ** c["fail_streak"], 1800)
            self.log("error", f"could not re-enable RTSP: {e}", c)

    def run(self):
        while True:
            with self.lock:
                targets = [c for c in self.cams.values()
                           if c.get("enabled") and c.get("password")]
            for c in targets:
                try:
                    self.check(c)
                except Exception as e:  # keep the loop alive whatever happens
                    self.log("error", f"unexpected error: {e!r}", c)
            self._wake.wait(self.opts["poll_interval"])
            self._wake.clear()
