"""LAN discovery of Ezviz/Hikvision-family cameras.

1. SADP: UDP multicast probe to 239.255.255.250:37020. Cameras answer with XML
   (IP, serial, model, ports). This is how Ezviz Studio / Hikvision SADP find devices.
2. Fallback: TCP connect scan of the local /24 for the SDK port (8000), for cameras
   that don't answer SADP. Those are reported as "unverified".
"""
import ipaddress
import re
import socket
import struct
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

SADP_GROUP, SADP_PORT = "239.255.255.250", 37020


def local_ipv4s():
    """Best-effort list of this host's IPv4 addresses (works with host networking)."""
    found = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; picks the default-route address
        found.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in found if not ip.startswith(("127.", "169.254.")))


def _text(root, tag):
    el = root.find(tag)
    return (el.text or "").strip() if el is not None else ""


def sadp_scan(timeout=4.0):
    devices = {}
    probe = ('<?xml version="1.0" encoding="utf-8"?><Probe><Uuid>%s</Uuid>'
             '<Types>inquiry</Types></Probe>' % str(uuid.uuid4()).upper()).encode()
    socks = []
    for ip in local_ipv4s() or ["0.0.0.0"]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.settimeout(0.3)
            for dest in ((SADP_GROUP, SADP_PORT), ("255.255.255.255", SADP_PORT)):
                try:
                    s.sendto(probe, dest)
                except OSError:
                    pass
            socks.append(s)
        except OSError:
            continue
    end = time.time() + timeout
    while time.time() < end:
        for s in socks:
            try:
                data, addr = s.recvfrom(8192)
            except (socket.timeout, OSError):
                continue
            try:
                root = ET.fromstring(data.decode("utf-8", "replace").strip())
            except ET.ParseError:
                continue
            if root.tag != "ProbeMatch":
                continue
            ip = _text(root, "IPv4Address") or addr[0]
            devices[ip] = {
                "ip": ip,
                "model": _text(root, "DeviceDescription"),
                "serial": _text(root, "DeviceSN"),
                "mac": _text(root, "MAC"),
                "sdk_port": int(_text(root, "CommandPort") or 8000),
                "activated": _text(root, "Activated"),
                "source": "sadp",
            }
    for s in socks:
        s.close()
    return devices


def probe_ip(ip, timeout=2.0):
    """Unicast SADP probe to one address. Returns device info dict or None."""
    probe = ('<?xml version="1.0" encoding="utf-8"?><Probe><Uuid>%s</Uuid>'
             '<Types>inquiry</Types></Probe>' % str(uuid.uuid4()).upper()).encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.4)
    try:
        s.sendto(probe, (ip, SADP_PORT))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = s.recvfrom(8192)
                root = ET.fromstring(data.decode("utf-8", "replace").strip())
            except (socket.timeout, ET.ParseError):
                continue
            except OSError:
                break
            if root.tag == "ProbeMatch" and addr[0] == ip:
                return {"ip": ip, "model": _text(root, "DeviceDescription"),
                        "serial": _text(root, "DeviceSN"), "mac": _text(root, "MAC"),
                        "sdk_port": int(_text(root, "CommandPort") or 8000),
                        "activated": _text(root, "Activated"), "source": "manual"}
    except OSError:
        pass
    finally:
        s.close()
    return None


def _port_open(ip, port, timeout=0.6):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def port_scan(known, ports=(8000,)):
    """Scan each local /24 for open SDK ports; skip IPs already found via SADP."""
    nets = {ipaddress.ip_network(ip + "/24", strict=False) for ip in local_ipv4s()}
    targets = [str(h) for n in nets for h in n.hosts() if str(h) not in known]
    out = {}
    with ThreadPoolExecutor(64) as ex:
        for ip, ok in zip(targets, ex.map(lambda h: _port_open(h, ports[0]), targets)):
            if ok:
                out[ip] = {"ip": ip, "model": "", "serial": "", "mac": "",
                           "sdk_port": ports[0], "activated": "", "source": "portscan"}
    return out


def discover(timeout=4.0, fallback=True):
    devs = sadp_scan(timeout)
    if fallback:
        devs.update(port_scan(devs))
    return sorted(devs.values(), key=lambda d: tuple(int(p) for p in d["ip"].split(".")))


if __name__ == "__main__":
    import json
    print(json.dumps(discover(), indent=2))
