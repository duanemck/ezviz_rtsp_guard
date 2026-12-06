"""Thin ctypes wrapper around Hikvision's HCNetSDK (user-supplied, not bundled).

Only what we need: log in, send an ISAPI request through NET_DVR_STDXMLConfig, and
flip /ISAPI/EZVIZ/IPC/System/servicesSwitch rtsp=1.
"""
import ctypes
import json
import os
import sys
import threading
from ctypes import (POINTER, Structure, byref, c_char_p, c_int32, c_ubyte, c_uint16,
                    c_uint32, c_void_p, create_string_buffer)

SWITCH_URL = "/ISAPI/EZVIZ/IPC/System/servicesSwitch?format=json"
IS_WIN = sys.platform == "win32"
MAIN_LIB = "HCNetSDK.dll" if IS_WIN else "libhcnetsdk.so"

ERRORS = {
    1: "wrong user name or password",
    3: "SDK not initialised",
    7: "cannot connect to the camera",
    10: "camera did not answer (timeout)",
    17: "bad parameter",
    41: "SDK resources missing - the SDK folder is incomplete (copy the whole lib folder)",
}


class SdkError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class XmlIn(Structure):
    _fields_ = [("dwSize", c_uint32), ("lpRequestUrl", c_void_p), ("dwRequestUrlLen", c_uint32),
                ("lpInBuffer", c_void_p), ("dwInBufferSize", c_uint32), ("dwRecvTimeOut", c_uint32),
                ("byForceEncrpt", c_ubyte), ("byNumOfMultiPart", c_ubyte), ("byMIMEType", c_ubyte),
                ("byRes", c_ubyte * 29)]


class XmlOut(Structure):
    _fields_ = [("dwSize", c_uint32), ("lpOutBuffer", c_void_p), ("dwOutBufferSize", c_uint32),
                ("dwReturnedXMLSize", c_uint32), ("lpStatusBuffer", c_void_p),
                ("dwStatusSize", c_uint32), ("byRes", c_ubyte * 32)]


class LocalPath(Structure):  # NET_DVR_LOCAL_SDK_PATH
    _fields_ = [("sPath", ctypes.c_char * 256), ("byRes", c_ubyte * 128)]


def find_sdk_dir(root):
    """Locate the folder holding the main library anywhere under root."""
    if not root or not os.path.isdir(root):
        return None
    for dirpath, _dirs, files in os.walk(root):
        if MAIN_LIB in files:
            return dirpath
    return None


class Sdk:
    """Process-wide singleton; all SDK calls are serialised with one lock."""

    def __init__(self):
        self.lock = threading.RLock()
        self.lib = None
        self.dir = None
        self.error = None

    def load(self, root):
        with self.lock:
            if self.lib:
                return True
            d = find_sdk_dir(root)
            if not d:
                self.error = (f"{MAIN_LIB} not found under {root}. Copy the Hikvision "
                              "Device Network SDK 'lib' folder there (see the Documentation tab).")
                return False
            try:
                if IS_WIN:
                    os.add_dll_directory(d)
                    os.chdir(d)
                else:
                    os.environ["LD_LIBRARY_PATH"] = d + ":" + os.environ.get("LD_LIBRARY_PATH", "")
                    for dep in ("libcrypto.so.3", "libssl.so.3", "libhpr.so", "libHCCore.so"):
                        p = os.path.join(d, dep)
                        if os.path.exists(p):
                            ctypes.CDLL(p, mode=ctypes.RTLD_GLOBAL)
                lib = ctypes.CDLL(os.path.join(d, MAIN_LIB))
                lib.NET_DVR_Login_V30.restype = c_int32
                lib.NET_DVR_Login_V30.argtypes = [c_char_p, c_uint16, c_char_p, c_char_p, c_void_p]
                lib.NET_DVR_STDXMLConfig.restype = c_int32
                lib.NET_DVR_STDXMLConfig.argtypes = [c_int32, POINTER(XmlIn), POINTER(XmlOut)]
                lib.NET_DVR_Logout.argtypes = [c_int32]
                if not IS_WIN:  # tell the SDK where its components / OpenSSL live
                    for kind, name in ((2, "HCNetSDKCom"), (3, "libcrypto.so.3"), (4, "libssl.so.3")):
                        lp = LocalPath()
                        full = os.path.join(d, name)
                        if os.path.exists(full):
                            lp.sPath = full.encode()
                            lib.NET_DVR_SetSDKInitCfg(kind, byref(lp))
                if not lib.NET_DVR_Init():
                    raise OSError("NET_DVR_Init failed")
                lib.NET_DVR_SetConnectTime(5000, 2)
                lib.NET_DVR_SetLogToFile(0, None, 0)
                self.lib, self.dir, self.error = lib, d, None
                return True
            except OSError as e:
                self.error = f"Could not load the SDK from {d}: {e}"
                return False

    def _err(self):
        code = self.lib.NET_DVR_GetLastError()
        return code, ERRORS.get(code, f"SDK error {code}")

    def login(self, ip, user, password, port=8000):
        info = create_string_buffer(512)
        uid = self.lib.NET_DVR_Login_V30(ip.encode(), port, user.encode(), password.encode(), info)
        if uid < 0:
            code, msg = self._err()
            raise SdkError(f"login failed: {msg}", code)
        return uid

    def isapi(self, uid, request):
        """request is 'METHOD /path' or, for PUT, 'PUT /path\\r\\n<json>\\r\\n' as ONE blob
        (the camera ignores a PUT whose body is passed in a separate buffer)."""
        raw = request.encode()
        url = create_string_buffer(raw)
        out = create_string_buffer(64 * 1024)
        status = create_string_buffer(8 * 1024)
        i = XmlIn()
        i.dwSize = ctypes.sizeof(XmlIn)
        i.lpRequestUrl = ctypes.cast(url, c_void_p)
        i.dwRequestUrlLen = len(raw)
        i.dwRecvTimeOut = 10000
        o = XmlOut()
        o.dwSize = ctypes.sizeof(XmlOut)
        o.lpOutBuffer = ctypes.cast(out, c_void_p)
        o.dwOutBufferSize = len(out)
        o.lpStatusBuffer = ctypes.cast(status, c_void_p)
        o.dwStatusSize = len(status)
        if not self.lib.NET_DVR_STDXMLConfig(uid, byref(i), byref(o)):
            code, msg = self._err()
            raise SdkError(f"{request.split()[0]} failed: {msg}", code)
        return out.raw[:o.dwReturnedXMLSize].decode(errors="replace")

    # -- high level ---------------------------------------------------------------
    def test_login(self, ip, user, password, port=8000):
        with self.lock:
            uid = self.login(ip, user, password, port)
            self.lib.NET_DVR_Logout(uid)

    def enable_rtsp(self, ip, user, password, port=8000):
        """Returns 'already' if RTSP was on, 'enabled' after switching it on."""
        return self.set_rtsp(ip, user, password, True, port)

    def set_rtsp(self, ip, user, password, on, port=8000):
        """Returns 'already' if RTSP was already in the wanted state, else 'enabled'/'disabled'."""
        want = 1 if on else 0
        with self.lock:
            uid = self.login(ip, user, password, port)
            try:
                cur = json.loads(self.isapi(uid, "GET " + SWITCH_URL))
                if cur["servicesSwitch"].get("rtsp") == want:
                    return "already"
                cur["servicesSwitch"]["rtsp"] = want
                body = json.dumps(cur, separators=(",", ":"))
                resp = self.isapi(uid, "PUT " + SWITCH_URL + "\r\n" + body + "\r\n")
                if '"statusCode":1' not in resp.replace(" ", ""):
                    raise SdkError(f"camera did not acknowledge the change: {resp[:150]}")
                return "enabled" if on else "disabled"
            finally:
                self.lib.NET_DVR_Logout(uid)


SDK = Sdk()
