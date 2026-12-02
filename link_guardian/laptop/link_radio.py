#!/usr/bin/env python3
"""link_radio.py - the WiFi link between the BlueBoat and its Base Station, as the Base
Station's router sees it (2026-12-02, from the owner's link_monitor.py proof of concept).

The Base Station's WiFi router (192.168.2.3, a MikroTik) is the access point the boat's
radio is associated with. Its management interface (RouterOS API, plain TCP 8728) lists
the associated stations with the signal strength it receives from each, in dBm (closer to
0 = stronger) - the same value as its web page.

Used two ways:
  * as a module by `guardian.py watch` (the session companion MCS starts): a background
    `RadioPoller` reads the boat's row once a second and `guardian.py` publishes the raw
    reading in /link_guardian/status ("link"); MCS turns it into the SIGNAL STRENGTH bar,
    the weak-link alarm, the red area of the map and the weak-link return;
  * as a standalone tool on the laptop, while connected to the boat, like the POC:

        python3 link_guardian/laptop/link_radio.py --password <router password>

    prints one line a second: time | WiFi signal strength (dBm, %, level).

Levels (the POC's rule of thumb, not yet checked on our boat; MCS reads its own copy of
the thresholds from its config so they can be tuned in the field):
    GOOD >= -65 dBm | FAIR -65..-75 | WEAK - risky -75..-82 | BAD - loss likely < -82
The % only rescales dBm: -100 dBm = 0 %, -50 dBm or better = 100 % (2 x (dBm + 100)).

Stdlib only, no ROS. The router password comes from --password or the environment
variable BLUEBOAT_BS_PASSWORD (never put it on a command line MCS echoes).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import threading
import time

DEFAULT_HOST = "192.168.2.3"     # Base Station WiFi router (access point)
DEFAULT_PORT = 8728              # RouterOS API, plain
DEFAULT_USER = "admin"
PASSWORD_ENV = "BLUEBOAT_BS_PASSWORD"
SETTINGS_ENV = "BLUEBOAT_LINK"   # JSON {enabled, host, port, user, poll_s, boat_mac} (MCS)
# The boat's own addresses (autopilot, two sonars, USBL): a station whose last IP is one
# of them is the boat's radio.
BOAT_IPS = ("192.168.2.2", "192.168.2.92", "192.168.2.93", "192.168.2.94")

# The POC's levels (CLI only; MCS classifies with its own configurable copy).
GOOD_DBM, FAIR_DBM, BAD_DBM = -65, -75, -82

# Reading states (the "state" field of a reading):
#   ok             the boat's row was read: dbm is set
#   no_boat        the router answers but the boat is not associated (link gone)
#   unreachable    the router cannot be reached from the laptop (cable, address)
#   login_refused  wrong user / password
#   error          anything else (no registration table, protocol error)
#   off            polling disabled
OK, NO_BOAT, UNREACHABLE, LOGIN_REFUSED, ERROR, OFF = (
    "ok", "no_boat", "unreachable", "login_refused", "error", "off")


# --------------------------------------------------------------------------- RouterOS API
class LoginRefused(Exception):
    """The router refused the user / password (not an OSError: never 'unreachable')."""


class RouterOS:
    """Minimal client for the MikroTik RouterOS API (plain, TCP 8728)."""

    def __init__(self, host, user, password, port=DEFAULT_PORT, timeout=2.0):
        self.host, self.user, self.password = host, user, password
        self.port, self.timeout = port, timeout
        self.sock = None

    # word encoding of the API protocol
    @staticmethod
    def _enc_len(n):
        if n < 0x80:
            return bytes([n])
        if n < 0x4000:
            return (n | 0x8000).to_bytes(2, "big")
        if n < 0x200000:
            return (n | 0xC00000).to_bytes(3, "big")
        if n < 0x10000000:
            return (n | 0xE0000000).to_bytes(4, "big")
        return b"\xF0" + n.to_bytes(4, "big")

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("connection closed by router")
            buf += chunk
        return buf

    def _read_len(self):
        c = self._recv_exact(1)[0]
        if c < 0x80:
            return c
        if c < 0xC0:
            return ((c & 0x3F) << 8) | self._recv_exact(1)[0]
        if c < 0xE0:
            return ((c & 0x1F) << 16) | int.from_bytes(self._recv_exact(2), "big")
        if c < 0xF0:
            return ((c & 0x0F) << 24) | int.from_bytes(self._recv_exact(3), "big")
        return int.from_bytes(self._recv_exact(4), "big")

    def _send(self, words):
        data = b"".join(self._enc_len(len(w.encode())) + w.encode() for w in words)
        self.sock.sendall(data + b"\x00")

    def _read_sentence(self):
        words = []
        while True:
            n = self._read_len()
            if n == 0:
                return words
            words.append(self._recv_exact(n).decode(errors="replace"))

    def talk(self, words):
        """Send one command; return (list of !re dicts, final reply type, final attrs)."""
        self._send(words)
        rows = []
        while True:
            s = self._read_sentence()
            if not s:
                continue
            kind, attrs = s[0], {}
            for w in s[1:]:
                if w.startswith("="):
                    k, _, v = w[1:].partition("=")
                    attrs[k] = v
            if kind == "!re":
                rows.append(attrs)
            elif kind in ("!done", "!trap", "!fatal"):
                if kind == "!trap":  # a !trap is followed by its own !done; read it
                    with contextlib.suppress(Exception):   # best effort: the !trap is the answer
                        self._read_sentence()
                return rows, kind, attrs

    def connect(self):
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.settimeout(self.timeout)
        _, kind, attrs = self.talk(["/login", f"=name={self.user}", f"=password={self.password}"])
        if kind == "!done" and "ret" in attrs:  # RouterOS before 6.43: challenge-response
            chal = bytes.fromhex(attrs["ret"])
            md5 = hashlib.md5(b"\x00" + self.password.encode() + chal).hexdigest()
            _, kind, attrs = self.talk(["/login", f"=name={self.user}", f"=response=00{md5}"])
        if kind != "!done":
            msg = attrs.get("message", kind)
            self.close()
            raise LoginRefused(f"login refused: {msg}")

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def registration_table(self):
        if self.sock is None:
            self.connect()
        for path in ("/interface/wireless/registration-table/print",  # legacy wireless (Groove)
                     "/interface/wifi/registration-table/print"):     # newer 'wifi' package
            rows, kind, attrs = self.talk([path, "=stats="])
            if kind == "!trap":  # maybe '=stats=' unsupported: retry plain
                rows, kind, attrs = self.talk([path])
            if kind == "!done":
                return rows
        raise RuntimeError(f"no registration table: {attrs.get('message', kind)}")


# --------------------------------------------------------------------------- reading
def parse_dbm(value):
    """'-62', '-62@HT20-7', '-62dBm@6Mbps' -> -62 (int) or None."""
    m = re.match(r"\s*(-?\d+)", value or "")
    return int(m.group(1)) if m else None


def pct(dbm):
    """The POC's percentage: -100 dBm = 0 %, -50 dBm or better = 100 %."""
    return max(0, min(100, 2 * (dbm + 100)))


def level(dbm):
    """The POC's rule-of-thumb level (not yet checked on our boat and site)."""
    if dbm >= GOOD_DBM:
        return "GOOD"
    if dbm >= FAIR_DBM:
        return "FAIR"
    if dbm >= BAD_DBM:
        return "WEAK - risky"
    return "BAD - loss likely"


def pick_row(rows, boat_mac=""):
    """The boat's station among the router's registration rows: (row or None, warning).

    The configured MAC if any (absent = the boat is not associated); otherwise the only
    row; otherwise the row whose last IP is one of the boat's addresses; otherwise the
    first row, with a warning (another device on the Base Station WiFi could be read as
    the boat)."""
    if not rows:
        return None, ""
    if boat_mac:
        want = boat_mac.strip().lower()
        for r in rows:
            if (r.get("mac-address") or "").lower() == want:
                return r, ""
        return None, ""
    if len(rows) == 1:
        return rows[0], ""
    for r in rows:
        if (r.get("last-ip") or "") in BOAT_IPS:
            return r, ""
    return rows[0], f"{len(rows)} stations on the Base Station WiFi: set the boat's MAC"


def reading_from_rows(rows, boat_mac=""):
    """One reading (a plain dict) from the registration table."""
    row, warning = pick_row(rows, boat_mac)
    if row is None:
        return {"state": NO_BOAT, "dbm": None, "clients": len(rows), "mac": "",
                "warning": warning, "detail": "boat not on the Base Station WiFi"}
    dbm = parse_dbm(row.get("signal-strength") or row.get("signal"))
    if dbm is None:
        return {"state": ERROR, "dbm": None, "clients": len(rows),
                "mac": row.get("mac-address", ""), "warning": warning,
                "detail": "no signal strength in the boat's row"}
    return {"state": OK, "dbm": dbm, "clients": len(rows), "mac": row.get("mac-address", ""),
            "warning": warning, "detail": ""}


def describe(reading):
    """The POC's one-line text for a reading."""
    st = reading.get("state")
    if st == NO_BOAT:
        return "Signal strength: NO BOAT on the WiFi"
    if st == LOGIN_REFUSED:
        return f"Signal strength: router {reading.get('detail')} (try --user/--password)"
    if st == UNREACHABLE:
        return "Signal strength: router UNREACHABLE"
    if st == OFF:
        return "Signal strength: not polled"
    dbm = reading.get("dbm")
    if dbm is None:
        return f"Signal strength: ? ({reading.get('detail', '')})"
    text = f"Signal strength: {dbm} dBm ({pct(dbm)} %)  {level(dbm)}"
    if reading.get("warning"):
        text += f"  [{reading['warning']}]"
    return text


class RadioPoller(threading.Thread):
    """Polls the router in the background so a dead link never freezes its user.

    ``snapshot()`` returns the last reading plus ``age_s`` (seconds since the last
    reading that reached the router: ok or no_boat; None before the first) - ages,
    never absolute times, because the reader may run in another process."""

    def __init__(self, host=DEFAULT_HOST, user=DEFAULT_USER, password="", period=1.0,
                 port=DEFAULT_PORT, boat_mac="", timeout=2.0):
        super().__init__(daemon=True, name="link-radio")
        self.api = RouterOS(host, user, password, port=port, timeout=timeout)
        self.period = max(0.2, float(period))
        self.boat_mac = boat_mac
        self._lock = threading.Lock()
        self._reading = {"state": ERROR, "dbm": None, "clients": 0, "mac": "",
                         "warning": "", "detail": "waiting for the first reading"}
        self._good_t = None              # time.monotonic() of the last router answer
        self._stop = threading.Event()

    def poll_once(self):
        try:
            reading = reading_from_rows(self.api.registration_table(), self.boat_mac)
        except LoginRefused as e:
            reading = {"state": LOGIN_REFUSED, "dbm": None, "clients": 0, "mac": "",
                       "warning": "", "detail": str(e)}
            self.api.close()
        except OSError as e:          # refused, timeout, no route, closed
            reading = {"state": UNREACHABLE, "dbm": None, "clients": 0, "mac": "",
                       "warning": "", "detail": f"{self.api.host}:{self.api.port} ({e})"}
            self.api.close()
        except Exception as e:  # noqa: BLE001 - any failure is a reading, never a crash
            reading = {"state": ERROR, "dbm": None, "clients": 0, "mac": "",
                       "warning": "", "detail": str(e)}
            self.api.close()
        with self._lock:
            self._reading = reading
            if reading["state"] in (OK, NO_BOAT):
                self._good_t = time.monotonic()
        return reading

    def run(self):
        while not self._stop.is_set():
            t0 = time.monotonic()
            self.poll_once()
            self._stop.wait(max(0.0, self.period - (time.monotonic() - t0)))

    def stop(self):
        self._stop.set()

    def snapshot(self):
        with self._lock:
            out = dict(self._reading)
            out["age_s"] = (None if self._good_t is None
                            else round(time.monotonic() - self._good_t, 2))
        return out


def settings_from_env(environ=None):
    """The poller settings MCS passes to `guardian.py watch` in the environment:
    BLUEBOAT_LINK (JSON) and BLUEBOAT_BS_PASSWORD. Absent: the defaults (enabled)."""
    env = os.environ if environ is None else environ
    cfg = {"enabled": True, "host": DEFAULT_HOST, "port": DEFAULT_PORT, "user": DEFAULT_USER,
           "poll_s": 1.0, "boat_mac": ""}
    raw = env.get(SETTINGS_ENV, "")
    if raw:
        try:
            given = json.loads(raw)
        except ValueError:
            given = {}
        if isinstance(given, dict):
            cfg.update({k: v for k, v in given.items() if k in cfg})
    cfg["password"] = env.get(PASSWORD_ENV, "")
    return cfg


def poller_from_env(environ=None):
    """A RadioPoller (not started) from the environment, or None when disabled."""
    cfg = settings_from_env(environ)
    if not cfg["enabled"] or not cfg["host"]:
        return None
    return RadioPoller(host=str(cfg["host"]), user=str(cfg["user"]), password=cfg["password"],
                       period=float(cfg["poll_s"]), port=int(cfg["port"]),
                       boat_mac=str(cfg["boat_mac"] or ""))


# --------------------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description="Print the BlueBoat <-> Base Station WiFi signal "
                                             "strength once a second.")
    ap.add_argument("--host", default=DEFAULT_HOST, help=f"router address (default {DEFAULT_HOST})")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="RouterOS API port (8728)")
    ap.add_argument("--user", default=DEFAULT_USER, help="router admin login (default admin)")
    ap.add_argument("--password", default=None,
                    help=f"router admin password (default: ${PASSWORD_ENV}, else empty)")
    ap.add_argument("--boat-mac", default="", help="the boat radio's MAC (several stations)")
    ap.add_argument("--period", type=float, default=1.0, help="seconds between lines")
    args = ap.parse_args()
    password = args.password if args.password is not None else os.environ.get(PASSWORD_ENV, "")
    radio = RadioPoller(args.host, args.user, password, args.period, port=args.port,
                        boat_mac=args.boat_mac)
    radio.start()
    try:
        while True:
            time.sleep(args.period)
            print(f"{time.strftime('%H:%M:%S')}  |  {describe(radio.snapshot())}", flush=True)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
