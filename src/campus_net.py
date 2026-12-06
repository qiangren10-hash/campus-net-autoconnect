#!/usr/bin/env python3
"""Auto connect to the DLU campus network (SRun portal)."""

import argparse
import base64
import ctypes
import hashlib
import hmac
import json
import os
import re
import socket
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

CUSTOM_ALPHABET = "LVoJPiCN2R8G90yg+hmFHuacZ1OWMnrsSTXkYpUq/3dlbfKwv6xztjI7DeBE45QA"
STANDARD_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
B64_TRANS = str.maketrans(STANDARD_ALPHABET, CUSTOM_ALPHABET)
MASK = 0xFFFFFFFF
DELTA = 0x9E3779B9


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def filetime_value(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def get_cpu_usage(sample_seconds=1.0):
    try:
        idle1 = FILETIME()
        kernel1 = FILETIME()
        user1 = FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kernel1), ctypes.byref(user1))
        time.sleep(sample_seconds)
        idle2 = FILETIME()
        kernel2 = FILETIME()
        user2 = FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kernel2), ctypes.byref(user2))
        kernel_delta = filetime_value(kernel2) - filetime_value(kernel1)
        user_delta = filetime_value(user2) - filetime_value(user1)
        idle_delta = filetime_value(idle2) - filetime_value(idle1)
        total = kernel_delta + user_delta
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, (1.0 - idle_delta / total) * 100.0))
    except Exception:
        return 0.0


def is_system_busy(config):
    threshold = float(config.get("BusyCpuThreshold", 45))
    sample = float(config.get("BusySampleSeconds", 1.0))
    return get_cpu_usage(sample) >= threshold


def words_from_string(text, add_length):
    words = []
    for i in range(0, len(text), 4):
        chunk = text[i:i + 4]
        value = 0
        for j, char in enumerate(chunk):
            value |= ord(char) << (8 * j)
        words.append(value & MASK)
    if add_length:
        words.append(len(text))
    return words


def bytes_from_words(words):
    result = bytearray()
    for word in words:
        result.append(word & 0xFF)
        result.append((word >> 8) & 0xFF)
        result.append((word >> 16) & 0xFF)
        result.append((word >> 24) & 0xFF)
    return bytes(result)


def xxtea_encode(text, key):
    v = words_from_string(text, True)
    k = words_from_string(key, False)
    while len(k) < 4:
        k.append(0)
    n = len(v) - 1
    if n < 0:
        return b""
    z = v[n]
    y = v[0]
    rounds = 6 + 52 // (n + 1)
    d = 0
    while rounds > 0:
        rounds -= 1
        d = (d + DELTA) & MASK
        e = (d >> 2) & 3
        for p in range(n):
            y = v[p + 1]
            m = (((z >> 5) & MASK) ^ ((y << 2) & MASK)) & MASK
            m = (m + ((((y >> 3) & MASK) ^ ((z << 4) & MASK) ^ (d ^ y)) & MASK)) & MASK
            m = (m + ((k[(p & 3) ^ e] ^ z) & MASK)) & MASK
            v[p] = (v[p] + m) & MASK
            z = v[p]
        p = n
        y = v[0]
        m = (((z >> 5) & MASK) ^ ((y << 2) & MASK)) & MASK
        m = (m + ((((y >> 3) & MASK) ^ ((z << 4) & MASK) ^ (d ^ y)) & MASK)) & MASK
        m = (m + ((k[(p & 3) ^ e] ^ z) & MASK)) & MASK
        v[n] = (v[n] + m) & MASK
        z = v[n]
    return bytes_from_words(v)


def encode_info(info, token):
    raw = json.dumps(info, separators=(",", ":"), ensure_ascii=False)
    encrypted = xxtea_encode(raw, token)
    encoded = base64.b64encode(encrypted).decode("ascii").translate(B64_TRANS)
    return "{SRBX1}" + encoded


def parse_jsonp(text):
    text = text.strip()
    match = re.match(r"^[^(]*\((.*)\)\s*;?\s*$", text, re.S)
    if match:
        return json.loads(match.group(1))
    return json.loads(text)


def base_dir():
    if getattr(sys, "frozen", False):
        directory = Path(os.environ.get("APPDATA", str(Path.home()))) / "猪猪防断联"
        directory.mkdir(parents=True, exist_ok=True)
        return directory
    return Path(__file__).parent


def load_config():
    path = base_dir() / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))


def make_logger(config, verbose):
    log_path = base_dir() / config.get("LogFile", "logs/connect.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(message, level="INFO"):
        line = "{} [{}] {}".format(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), level, message)
        try:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
        if verbose or level in ("ERROR", "WARN"):
            try:
                print(line)
            except UnicodeEncodeError:
                print(line.encode("ascii", "replace").decode("ascii"))
    return log


def current_ssid():
    try:
        completed = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True, text=True, encoding="gbk", errors="ignore", timeout=15
        )
        match = re.search(r"^\s*SSID\s*:\s*(.+)$", completed.stdout, re.M)
        if match:
            return match.group(1).strip()
    except Exception:
        pass
    return ""


def ensure_wifi(config, log):
    name = config.get("WifiName", "")
    if not name:
        return
    ssid = current_ssid()
    if ssid and ssid.lower() == name.lower():
        log("WiFi already connected: " + ssid)
        return
    log("Connecting WiFi: " + name)
    try:
        subprocess.run(
            ["netsh", "wlan", "connect", 'name="{}"'.format(name)],
            capture_output=True, text=True, encoding="gbk", errors="ignore", timeout=20
        )
        time.sleep(4)
    except Exception as exc:
        log("WiFi connect failed: {}".format(exc), "WARN")


def portal_base(config):
    return config.get("PortalBase", "http://10.17.10.166").rstrip("/")


def rad_user_info(config):
    url = portal_base(config) + "/cgi-bin/rad_user_info"
    try:
        response = requests.get(
            url,
            params={"callback": "cb", "ac_id": config.get("AcId", "3")},
            timeout=config.get("TimeoutSeconds", 10)
        )
        return parse_jsonp(response.text)
    except Exception:
        return None


def get_client_ip(config):
    url = portal_base(config) + "/srun_portal_pc"
    timeout = max(10, config.get("TimeoutSeconds", 10))
    for _ in range(3):
        try:
            response = requests.get(
                url,
                params={"ac_id": config.get("AcId", "3"), "theme": config.get("Theme", "pro")},
                timeout=timeout
            )
            match = re.search(r'\bib\s*:\s*"(\d+\.\d+\.\d+\.\d+)"', response.text)
            if match:
                return match.group(1)
        except Exception:
            pass
    data = rad_user_info(config)
    if data:
        for key in ("online_ip", "client_ip"):
            if data.get(key):
                return data[key]
    return ""


def check_external(config):
    url = config.get("CheckUrl", "http://www.baidu.com")
    try:
        response = requests.get(url, timeout=config.get("TimeoutSeconds", 10), allow_redirects=True)
        if response.status_code != 200:
            return False
        final_host = urlparse(response.url).hostname
        portal_host = urlparse(portal_base(config)).hostname
        return final_host != portal_host
    except Exception:
        return False


def is_online(config, client_ip):
    data = rad_user_info(config)
    if data is not None:
        if data.get("error") != "ok":
            return False
        detail = data.get("online_device_detail")
        if detail:
            try:
                devices = json.loads(detail)
                for device in devices.values():
                    if device.get("ip") == client_ip:
                        return True
            except Exception:
                pass
        if client_ip and data.get("online_ip") == client_ip:
            return True
        return False
    return check_external(config)


def logout_once(config, log):
    client_ip = get_client_ip(config)
    params = {
        "callback": "jQuery",
        "action": "logout",
        "username": config["Username"],
        "ip": client_ip,
        "ac_id": str(config.get("AcId", "3"))
    }
    try:
        response = requests.get(
            portal_base(config) + "/cgi-bin/srun_portal",
            params=params,
            timeout=config.get("TimeoutSeconds", 10)
        )
        result = parse_jsonp(response.text)
        log("Logout result: " + json.dumps(result, ensure_ascii=False)[:500])
        return result.get("error") == "ok" or result.get("res") == "ok"
    except Exception as exc:
        log("Logout failed: {}".format(exc), "ERROR")
        return False


def login_once(config, client_ip, log):
    if not client_ip:
        log("Cannot detect client IP.", "ERROR")
        return False

    base = portal_base(config)
    username = config["Username"]
    password = config["Password"]
    ac_id = str(config.get("AcId", "3"))
    timeout = config.get("TimeoutSeconds", 10)

    try:
        challenge_response = requests.get(
            base + "/cgi-bin/get_challenge",
            params={"callback": "jQuery", "username": username, "ip": client_ip, "ac_id": ac_id},
            timeout=timeout
        )
        challenge = parse_jsonp(challenge_response.text)
    except Exception as exc:
        log("Get challenge failed: {}".format(exc), "ERROR")
        return False

    token = challenge.get("challenge")
    if not token:
        log("No challenge token: {}".format(str(challenge)[:200]), "ERROR")
        return False

    n = 200
    login_type = 1
    info = encode_info(
        {
            "username": username,
            "password": password,
            "ip": client_ip,
            "acid": ac_id,
            "enc_ver": "srun_bx1"
        },
        token
    )

    mode = config.get("Md5Mode", "auto").lower()
    if mode == "hmac":
        modes = ["hmac"]
    elif mode == "plain":
        modes = ["plain"]
    else:
        modes = ["hmac", "plain"]

    for current_mode in modes:
        if current_mode == "hmac":
            hmd5 = hmac.new(token.encode(), password.encode(), hashlib.md5).hexdigest()
        else:
            hmd5 = hashlib.md5((password + token).encode()).hexdigest()

        checksum_text = (
            token + username + token + hmd5 + token + ac_id + token + client_ip +
            token + str(n) + token + str(login_type) + token + info
        )
        chksum = hashlib.sha1(checksum_text.encode()).hexdigest()

        params = {
            "callback": "jQuery",
            "action": "login",
            "username": username,
            "password": "{MD5}" + hmd5,
            "os": "Windows NT",
            "name": "Windows",
            "double_stack": 0,
            "chksum": chksum,
            "info": info,
            "ac_id": ac_id,
            "ip": client_ip,
            "n": n,
            "type": login_type
        }

        try:
            auth_response = requests.get(base + "/cgi-bin/srun_portal", params=params, timeout=timeout)
            result = parse_jsonp(auth_response.text)
        except Exception as exc:
            log("Login request failed ({}): {}".format(current_mode, exc), "ERROR")
            continue

        log("Auth result ({}): {}".format(current_mode, json.dumps(result, ensure_ascii=False)[:1000]))

        if result.get("error") == "ok" or result.get("res") == "ok":
            if result.get("suc_msg") == "ip_already_online_error":
                log("IP was already online.")
            else:
                log("Login accepted by portal.")
            return True

        message = str(result.get("error_msg", "") or result.get("ecode", ""))
        if "chksum" in message.lower():
            continue
    return False


def main():
    parser = argparse.ArgumentParser(description="Auto connect DLU campus network")
    parser.add_argument("--once", action="store_true", help="run one check only")
    parser.add_argument("--verbose", action="store_true", help="print logs to console")
    parser.add_argument("--no-wifi", action="store_true", help="do not touch WiFi connection")
    parser.add_argument("--relogin", action="store_true", help="force a login attempt even when online")
    parser.add_argument("--logout", action="store_true", help="logout current IP and exit")
    args = parser.parse_args()

    config = load_config()
    log = make_logger(config, args.verbose)

    if args.logout:
        logout_once(config, log)
        return
    online_interval = max(10, int(config.get("IntervalSeconds", 60)))
    busy_interval = max(60, int(config.get("BusyIntervalSeconds", 600)))
    offline_interval = max(5, int(config.get("OfflineIntervalSeconds", 15)))
    log("CampusNetAutoConnect started.")

    while True:
        client_ip = get_client_ip(config)
        if is_online(config, client_ip) and not args.relogin:
            busy = is_system_busy(config)
            wait = busy_interval if busy else online_interval
            log("Online. IP: {}. Next check in {}s{}".format(client_ip, wait, " (system busy)" if busy else ""))
            if args.once:
                break
            time.sleep(wait)
            continue

        if not args.no_wifi:
            ensure_wifi(config, log)
            client_ip = get_client_ip(config)
            if is_online(config, client_ip):
                busy = is_system_busy(config)
                wait = busy_interval if busy else online_interval
                log("Online after WiFi check. IP: {}. Next check in {}s{}".format(client_ip, wait, " (system busy)" if busy else ""))
                if args.once:
                    break
                time.sleep(wait)
                continue

        log("Network is offline. Trying to login. IP: " + client_ip)
        if login_once(config, client_ip, log):
            time.sleep(3)
            if is_online(config, client_ip):
                log("Connected to campus network.")
            else:
                log("Portal accepted login but network check still fails.", "WARN")
        else:
            log("Login failed.", "ERROR")

        if args.once:
            break
        time.sleep(offline_interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print("Fatal error: {}".format(exc), file=sys.stderr)
        sys.exit(1)
