#!/usr/bin/env python3
"""
Laptop side of the BlueBoat connection-loss guardian (see ../README.md).

The guardian itself is a Lua script on the autopilot (../autopilot/link_guardian.lua);
it is the only part that can act once the WiFi link is gone. This tool prepares and
supervises it while the link is up, through the MAVROS node of a running BlueBoat
launch. The Mission Control Station starts `watch` with every real-robot session and
drives everything else from its GUARDIAN box; the subcommands also work from a terminal.

    guardian.py check [--json]  read-only: installed, configured, ready?
    guardian.py setup           write the recommended ArduPilot failsafe parameters
    guardian.py on | off        set the session flag LGRD_ON on the autopilot
    guardian.py reclaim         Take back control: the script gives the boat back to our
                                stack (since 2026-12-02 only on this order or at OFF, never
                                by itself at the first heartbeat)
    guardian.py set-home        Guardian Home = the boat's position now (the trail restarts
                                there: a link loss brings the boat back to this point)
    guardian.py watch           session companion (started by MCS): keeps the guardian ON,
                                reports on /link_guardian/status (with the Guardian Home the
                                script announces), obeys /link_guardian/command (including
                                set_home, and safety_load / safety_clear: the run's safety way
                                back, uploaded as the autopilot's mission - README §2)

Weak link (2026-12-02): `watch` also reads the WiFi link as the Base Station's router sees
it (link_radio.py, settings from MCS in the environment) and publishes it ("link"), and
obeys MCS's weak-link return orders rth_start / rth_stop (LGRD_RTH 1 / 3; README §2), on a
thread of their own so they never wait behind another command.

Safety review (2026-12-03): MCS's E-STOP sends rth_estop (LGRD_RTH 4: the script latches
it, never re-arms that boat, and hands back if it is in charge), and `watch` reports the
script's alive signal (NAMED_VALUE_FLOAT "LGRD", read from /uas1/mavlink_source) as
"script" in its status: its silence means the boat is not protected. The boat's delays chosen on
the laptop (MCS's "?" window, BLUEBOAT_GUARDIAN in the environment, and the command
guardian_params) are the reference of Check and setup.

The Guardian Home (2026-11-26) is the script's: where the guardian came ON, or where the
operator pressed Set Home. The script keeps ArduPilot's HOME on it; nothing here moves HOME
any more (until 2026-11-26 `watch` moved it to each run start and back).

Arming is not done here: robot_interface arms the autopilot when a session connects
(before going to override), and the script arms it itself if it has to take over.

Run it from a terminal with the workspace sourced:
    source ~/ros2_ws/install/setup.bash
    python3 link_guardian/laptop/guardian.py check
"""

# ROS isolation (2026-12-11): this node joins ROS on this PC only,
# whatever the shell that started it says.
import os as _os

_os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
for _var in ("ROS_STATIC_PEERS", "ROS_LOCALHOST_ONLY"):
    _os.environ.pop(_var, None)

import argparse
import json
import os
import queue
import struct
import sys
import threading
import time
from collections import deque

import link_radio  # beside this file (the script's own folder is on sys.path)
import rclpy
from mavros_msgs.msg import (
    HomePosition,
    Mavlink,
    State,
    StatusText,
    Waypoint,
    WaypointList,
)
from mavros_msgs.srv import ParamPull, SetMode, WaypointPull, WaypointPush
from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
from rcl_interfaces.srv import GetParameters, SetParameters
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from std_srvs.srv import Trigger

STATUS_TOPIC = "/link_guardian/status"
COMMAND_TOPIC = "/link_guardian/command"

# --- What the guardian needs on the autopilot ------------------------------------
# (name, recommended value, level when different, why). Applied by `setup`, verified
# by `check`. Level 'fail' blocks READY; 'warn' is shown but does not.
RECOMMENDED = [
    ("SCR_ENABLE", 1, "fail", "Lua scripting on (restart the autopilot after changing it)"),
    ("FS_GCS_ENABLE", 1, "warn", "ArduPilot's own GCS failsafe as a backstop"),
    ("FS_ACTION", 1, "warn", "failsafe action = RTL (the backstop if the script is dead)"),
    ("FS_GCS_TIMEOUT", 20, "warn", "backstop fires after the guardian (LGRD_TIMEOUT 15 s)"),
    ("FS_THR_ENABLE", 0, "warn", ("no RC receiver on the boat: the radio failsafe would "
                                  "fire while armed (set 1 only with a hand transmitter)")),
    ("LGRD_TIMEOUT", 15, "warn", "s of laptop silence before the guardian retraces the path"),
    ("LGRD_NEUTRAL", 7, "warn", ("s of laptop silence before neutral thrust (2026-12-02, "
                                  "was 3: rides out short WiFi gaps)")),
]
OPTIONAL_PARAMS = {"FS_GCS_TIMEOUT"}     # absent on older firmware
SCRIPT_PARAMS = {"LGRD_TIMEOUT", "LGRD_NEUTRAL"}   # exist only once the script runs
# Verified by `check` only, never written by `setup` (a bitmask the owner may have tuned).
ARMING_CHECK_WHY = ("0 disables Rover's pre-arm motor check, which is what refuses arming on "
                    "passthrough and before the thrusters' output range is set (link_guardian/docs.md §6)")
# Created by the script itself on its first run.
GUARDIAN_PARAMS = ["LGRD_ENABLE", "LGRD_ON", "LGRD_SYSID", "LGRD_COMPID", "LGRD_DETECT",
                   "LGRD_NEUTRAL", "LGRD_TRAIL_D", "LGRD_SAFE", "LGRD_HOME", "LGRD_RTH"]

def reference_problem(neutral, timeout):
    """Why (neutral, timeout) cannot be the boat's delays, or None."""
    try:
        neutral, timeout = float(neutral), float(timeout)
    except (TypeError, ValueError):
        return "neutral and takeover delays must be numbers"
    if not NEUTRAL_RANGE_S[0] <= neutral <= NEUTRAL_RANGE_S[1]:
        return f"neutral delay between {NEUTRAL_RANGE_S[0]:g} and {NEUTRAL_RANGE_S[1]:g} s"
    if not TIMEOUT_RANGE_S[0] <= timeout <= TIMEOUT_RANGE_S[1]:
        return f"takeover delay between {TIMEOUT_RANGE_S[0]:g} and {TIMEOUT_RANGE_S[1]:g} s"
    if neutral != 0 and neutral >= timeout:
        return "the neutral delay must be shorter than the takeover delay (or 0 = off)"
    return None


def set_reference(neutral, timeout):
    """Make (neutral, timeout) the recommended LGRD_NEUTRAL / LGRD_TIMEOUT (and keep
    FS_GCS_TIMEOUT's recommendation above the takeover). Raises ValueError."""
    problem = reference_problem(neutral, timeout)
    if problem:
        raise ValueError(problem)
    neutral, timeout = float(neutral), float(timeout)
    for i, (name, _want, level, why) in enumerate(RECOMMENDED):
        if name == "LGRD_NEUTRAL":
            RECOMMENDED[i] = (name, neutral, level, why)
        elif name == "LGRD_TIMEOUT":
            RECOMMENDED[i] = (name, timeout, level, why)
        elif name == "FS_GCS_TIMEOUT":
            RECOMMENDED[i] = (name, max(20.0, timeout + FS_MARGIN_S), level,
                              f"backstop fires after the guardian (LGRD_TIMEOUT {timeout:g} s)")


def reference_from_env(environ=None):
    """The laptop's chosen delays from ``BLUEBOAT_GUARDIAN`` ({"neutral_s", "timeout_s"});
    None when absent. Raises ValueError when present but invalid."""
    raw = (os.environ if environ is None else environ).get(GUARDIAN_ENV)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        ref = float(d["neutral_s"]), float(d["timeout_s"])
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError(f"{GUARDIAN_ENV} unreadable: {e}") from e
    problem = reference_problem(*ref)
    if problem:
        raise ValueError(problem)
    return ref


# Safety way back (2026-11-25): uploaded as the autopilot's mission, item 0 = HOME
# placeholder, items 1..N = NAV_WAYPOINT. Limits match link_guardian.lua.
SAFE_MIN_POINTS, SAFE_MAX_POINTS = 2, 200
NAV_WAYPOINT = 16
SAFE_MATCH_DEG = 1e-6              # read-back tolerance (the autopilot stores 1e-7 deg)
SAFE_READY_TIMEOUT_S = 10.0        # wait for the script's "way back ... ready"

# Guardian Home (2026-11-26): LGRD_HOME 1 = Set Home, 3 = report; the script answers 0 / -1
# and announces "LinkGuard: home <lat 1e-7> <lon 1e-7> on|set|wayback" ("wayback",
# 2026-12-06: the end of a safety way back the guardian drove, from then on its Home).
HOME_SET, HOME_REPORT, HOME_REFUSED = 1, 3, -1
HOME_TIMEOUT_S = 5.0
HOME_SOURCES = {"on": "guardian ON", "set": "Set Home", "wayback": "safety way back end"}

# Weak-link return (2026-12-02): LGRD_RTH 1 = take over now (MCS's order after 5 s of a
# bad signal, the link still up); the script answers 2 (returning) or -1 (refused); 3 =
# give control back (Take back control, Turn OFF; an E-STOP is RTH_ESTOP below): the script
# hands back (it no longer does at the first heartbeat) and answers 0.
RTH_NONE, RTH_REQ, RTH_ACTIVE, RTH_REFUSED, RTH_HANDBACK = 0, 1, 2, -1, 3
# (2026-12-03, owner: an E-STOP is never undone by the guardian) MCS's E-STOP: the script
# latches it (never re-arms that boat, even after a link loss), hands back if it is in
# charge, and answers 0 ("E-STOP - control back" / "E-STOP kept").
RTH_ESTOP = 4
RTH_ANSWER_S = 3.0           # wait for the script's line after each write
RTH_RETRY_S = 1.0            # between two attempts
RTH_DEADLINE_S = 10.0        # give up an order after this (MCS sends it again)
HB_FRESH_S = 3.0             # the autopilot counts as heard within this (link_monitor's rule)
RTH_LINE_PREFIXES = ("LinkGuard: weak link", "LinkGuard: weak-link return",
                     "LinkGuard: return refused", "LinkGuard: guardian OFF - control back",
                     "LinkGuard: stopped by operator", "LinkGuard: control back",
                     "LinkGuard: laptop back - press", "LinkGuard: E-STOP",
                     "LinkGuard: laptop took the thrusters")

# (2026-12-03) The script's alive signal: NAMED_VALUE_FLOAT "LGRD" once a second, value
# 1000 + state code + 10 (E-STOP latched) + 100 (thrust stream lost: neutral). Read from
# MAVROS's raw stream (mavros_extras' debug_value plugin is not installed).
MAVLINK_SOURCE_TOPIC = "/uas1/mavlink_source"
MSG_NAMED_VALUE_FLOAT = 251
BEACON_NAME = "LGRD"
SCRIPT_STATES = {0: "idle", 1: "watch", 2: "arming", 3: "retrace", 4: "stage2", 5: "held"}

# (2026-12-02) The boat's delays, chosen on the laptop (MCS's "?" window): what Check
# compares with and Apply settings writes. MCS passes them in the environment.
GUARDIAN_ENV = "BLUEBOAT_GUARDIAN"
NEUTRAL_RANGE_S = (0.0, 60.0)
TIMEOUT_RANGE_S = (5.0, 120.0)
FS_MARGIN_S = 5.0          # FS_GCS_TIMEOUT kept at least this far above LGRD_TIMEOUT

# Thruster mapping, identical to blueboat_control's param_set.py.
RCIN1_PASSTHROUGH, RCIN3_PASSTHROUGH = 51, 53     # 'override' (our stack drives)
THROTTLE_RIGHT, THROTTLE_LEFT = 74, 73            # 'default' (autopilot drives)

# Modes the guardian or ArduPilot's failsafe put the boat in.
AUTONOMOUS_MODES = {"RTL", "SMART_RTL", "GUIDED", "LOITER", "HOLD"}
# Boat messages worth showing the operator.
MESSAGE_PREFIXES = ("LinkGuard", "PreArm", "Arm:", "Arming", "Failsafe", "GCS Failsafe")


class Guardian(Node):
    """One node, spun by a background executor thread. Every blocking helper below
    waits on futures from the calling thread, so it works from the CLI main thread and
    from the `watch` worker alike - never from inside a callback."""

    def __init__(self):
        super().__init__("link_guardian")
        self.state = None            # mavros_msgs/State
        self.state_t = None          # time.monotonic() of the last State with connected=True
        self.home = None             # mavros_msgs/HomePosition
        self.run_state = None        # dict from /blueboat/run_state
        self.param_mode = None       # '' / 'override' / 'default' from param_set
        self.messages = deque(maxlen=8)
        self.on_text = None          # hook used by `watch`
        self.on_command = None       # hook used by `watch`

        self.create_subscription(State, "/mavros/state", self._on_state, 10)
        self.create_subscription(HomePosition, "/mavros/home_position/home", self._on_home,
                                 QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                                            history=HistoryPolicy.KEEP_LAST))
        # BEST_EFFORT: MAVROS publishes the boat's messages best-effort; a reliable
        # subscriber is incompatible and receives nothing (seen 2026-12-01).
        self.create_subscription(StatusText, "/mavros/statustext/recv", self._on_text,
                                 QoSProfile(depth=50, reliability=ReliabilityPolicy.BEST_EFFORT,
                                            history=HistoryPolicy.KEEP_LAST))
        self.create_subscription(String, "/blueboat/run_state", self._on_run_state, 10)
        self.create_subscription(String, "/blueboat/param_mode", self._on_param_mode, 10)
        self.create_subscription(String, COMMAND_TOPIC, self._on_command, 10)
        self.mission = None          # last mavros_msgs/WaypointList seen
        self.mission_t = 0.0         # time.monotonic() it arrived
        self.create_subscription(WaypointList, "/mavros/mission/waypoints", self._on_mission, 10)
        # (2026-12-03) The script's alive signal, from the raw MAVLink stream.
        self.beacon_t = None         # time.monotonic() of the last "LGRD" value
        self.beacon_v = None
        self.create_subscription(Mavlink, MAVLINK_SOURCE_TOPIC, self._on_mavlink,
                                 QoSProfile(depth=50, reliability=ReliabilityPolicy.BEST_EFFORT,
                                            history=HistoryPolicy.KEEP_LAST))

        self.pull_cli = self.create_client(ParamPull, "/mavros/param/pull")
        self.get_cli = self.create_client(GetParameters, "/mavros/param/get_parameters")
        self.set_cli = self.create_client(SetParameters, "/mavros/param/set_parameters")
        self.mode_cli = self.create_client(SetMode, "/mavros/set_mode")
        self.home_req_cli = self.create_client(Trigger, "/mavros/home_position/req_update")
        self.mavros_get_cli = self.create_client(GetParameters, "/mavros/get_parameters")
        self.wp_push_cli = self.create_client(WaypointPush, "/mavros/mission/push")
        self.wp_pull_cli = self.create_client(WaypointPull, "/mavros/mission/pull")
        # The weak-link return's own clients: its thread never shares a client (and its
        # pending requests) with the command worker.
        self.rth_get_cli = self.create_client(GetParameters, "/mavros/param/get_parameters")
        self.rth_set_cli = self.create_client(SetParameters, "/mavros/param/set_parameters")
        self.status_pub = self.create_publisher(String, STATUS_TOPIC, 10)

        self._executor = SingleThreadedExecutor()
        self._executor.add_node(self)
        self._spin_thread = threading.Thread(target=self._spin, daemon=True)
        self._spin_thread.start()

    def _spin(self):
        try:
            self._executor.spin()
        except (ExternalShutdownException, KeyboardInterrupt):
            pass             # SIGINT / launch teardown: a clean exit

    def shutdown(self):
        # Stop the executor and let its thread leave rcl before the node goes away:
        # destroying a node under a waiting executor aborts the process.
        self._executor.shutdown(timeout_sec=2.0)
        self._spin_thread.join(timeout=3.0)
        self.destroy_node()

    # ---------------- subscriptions (executor thread; never block here) ----------------
    def _on_state(self, msg):
        self.state = msg
        # MAVROS publishes State on every autopilot heartbeat - and once more with
        # connected=False when its own timeout fires: only the former is a heartbeat.
        if msg.connected:
            self.state_t = time.monotonic()

    def _on_home(self, msg):
        self.home = msg

    def _on_text(self, msg):
        if msg.text.startswith(MESSAGE_PREFIXES):
            if parse_home(msg.text) is None and msg.text != "LinkGuard: home none":
                # (the Guardian Home line is shown as the HOME row and on the map)
                self.messages.append({"t": time.time(), "severity": int(msg.severity),
                                      "text": msg.text})
            if self.on_text:
                self.on_text(msg.text)

    def _on_mission(self, msg):
        self.mission = msg
        self.mission_t = time.monotonic()

    def _on_mavlink(self, msg):
        # Every message from the autopilot passes here: return at once for all but one.
        if msg.msgid != MSG_NAMED_VALUE_FLOAT or msg.compid != 1:
            return
        nv = parse_named_float(msg.payload64, msg.len)
        if nv is not None and nv[0] == BEACON_NAME:
            self.beacon_v = nv[1]
            self.beacon_t = time.monotonic()

    def script_report(self):
        """The script's alive signal: {seen, alive_age, state, estop_kept,
        stream_neutral} (``seen`` False: none since this companion started - an older
        script, or the script not running)."""
        if self.beacon_t is None:
            return {"seen": False, "alive_age": None, "state": None,
                    "estop_kept": False, "stream_neutral": False}
        rep = decode_beacon(self.beacon_v)
        rep.update(seen=True, alive_age=round(time.monotonic() - self.beacon_t, 2))
        return rep

    def _on_run_state(self, msg):
        try:
            self.run_state = json.loads(msg.data)
        except ValueError:
            pass

    def _on_param_mode(self, msg):
        self.param_mode = msg.data

    def _on_command(self, msg):
        if self.on_command is None:
            return
        try:
            cmd = json.loads(msg.data)
        except ValueError:
            return
        if isinstance(cmd, dict) and isinstance(cmd.get("cmd"), str):
            self.on_command(cmd)

    # ---------------- state helpers ----------------
    @property
    def connected(self):
        return self.state is not None and self.state.connected

    @property
    def run_running(self):
        return bool(self.run_state and self.run_state.get("state") == "running")

    def hb_age(self):
        """Seconds since the autopilot's last heartbeat (MAVROS State), None before one."""
        return None if self.state_t is None else time.monotonic() - self.state_t

    def hb_fresh(self):
        age = self.hb_age()
        return age is not None and age <= HB_FRESH_S

    # ---------------- blocking helpers (main or worker thread) ----------------
    def call(self, client, request, timeout=10.0):
        if not client.wait_for_service(timeout_sec=min(timeout, 5.0)):
            raise RuntimeError(f"service {client.srv_name} not available - is the BlueBoat launch running?")
        future = client.call_async(request)
        end = time.monotonic() + timeout
        while not future.done():
            if time.monotonic() > end:
                future.cancel()
                raise RuntimeError(f"{client.srv_name} did not answer within {timeout:.0f} s")
            time.sleep(0.02)
        return future.result()

    def wait_connected(self, timeout=15.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.connected:
                return True
            time.sleep(0.1)
        return False

    def pull_params(self, force=False):
        req = ParamPull.Request()
        req.force_pull = force
        res = self.call(self.pull_cli, req, timeout=60.0)
        if not res.success:
            raise RuntimeError("parameter pull from the autopilot failed")

    def get_params(self, names, cli=None):
        """{name: value or None (missing)} - values as int or float (mavros cache)."""
        req = GetParameters.Request()
        req.names = list(names)
        res = self.call(cli or self.get_cli, req)
        out = {}
        for name, v in zip(names, res.values):
            if v.type == ParameterType.PARAMETER_INTEGER:
                out[name] = v.integer_value
            elif v.type == ParameterType.PARAMETER_DOUBLE:
                out[name] = v.double_value
            else:
                out[name] = None
        return out

    def set_param(self, name, value, get_cli=None, set_cli=None):
        """Set one autopilot parameter, keeping its existing type. MAVROS only reports
        success once the autopilot has echoed the value. Returns the read-back."""
        current = self.get_params([name], cli=get_cli)[name]
        if current is None:
            raise RuntimeError(f"{name} does not exist on this autopilot")
        pv = ParameterValue()
        if isinstance(current, int):
            pv.type = ParameterType.PARAMETER_INTEGER
            pv.integer_value = int(value)
        else:
            pv.type = ParameterType.PARAMETER_DOUBLE
            pv.double_value = float(value)
        p = Parameter()
        p.name = name
        p.value = pv
        req = SetParameters.Request()
        req.parameters = [p]
        res = self.call(set_cli or self.set_cli, req, timeout=15.0)
        if not res.results[0].successful:
            raise RuntimeError(f"autopilot refused {name}={value}: {res.results[0].reason}")
        return self.get_params([name], cli=get_cli)[name]

    def set_mode(self, mode):
        req = SetMode.Request()
        req.base_mode = 0
        req.custom_mode = mode
        if not self.call(self.mode_cli, req).mode_sent:
            raise RuntimeError(f"mode {mode} not sent")
        end = time.monotonic() + 5.0
        while time.monotonic() < end:
            if self.state is not None and self.state.mode == mode:
                return
            time.sleep(0.1)
        raise RuntimeError(f"autopilot did not enter {mode} (still {self.state.mode if self.state else '?'})")

    def mavros_identity(self):
        """(system_id, component_id) MAVROS sends its heartbeat with, or None."""
        req = GetParameters.Request()
        req.names = ["system_id", "component_id"]
        res = self.call(self.mavros_get_cli, req, timeout=3.0)
        vals = [v.integer_value for v in res.values if v.type == ParameterType.PARAMETER_INTEGER]
        return tuple(vals) if len(vals) == 2 else None


def _fmt(v):
    return "MISSING" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))


def parse_named_float(payload64, length):
    """(name, value) of a NAMED_VALUE_FLOAT carried in a mavros_msgs/Mavlink, or None.
    The payload is uint64 words, little-endian; MAVLink 2 trims trailing zero bytes
    (the same unpacking as BlueBoat-Control's replay_attitude.mavlink_payload, copied:
    no module imports another's code)."""
    try:
        raw = b"".join(struct.pack("<Q", int(w) & 0xFFFFFFFFFFFFFFFF) for w in payload64)
        raw = raw[:int(length)].ljust(18, b"\0")
        _t, value, name = struct.unpack("<If10s", raw[:18])
    except (struct.error, TypeError, ValueError):
        return None
    return name.split(b"\0", 1)[0].decode("ascii", "replace"), float(value)


def decode_beacon(value):
    """The script's alive value -> {state, estop_kept, stream_neutral}."""
    v = round(float(value)) - 1000
    return {"state": SCRIPT_STATES.get(v % 10, str(v % 10)),
            "estop_kept": (v // 10) % 10 == 1,
            "stream_neutral": (v // 100) % 10 == 1}


# ======================================================================
#  Operations (shared by the CLI and `watch`); each returns (ok, detail)
# ======================================================================

def op_check(node, pull=True):
    """Readiness report: {ready, items[{name, level, text}], script, guardian_on,
    servo1, armed, mode}. Raises only when MAVROS itself is unreachable."""
    if pull:
        node.pull_params()
    names = list(dict.fromkeys([n for n, *_ in RECOMMENDED] + GUARDIAN_PARAMS
                               + ["ARMING_CHECK", "SERVO1_FUNCTION", "SERVO3_FUNCTION"]))
    v = node.get_params(names)
    items = []

    def item(name, level, text):
        items.append({"name": name, "level": level, "text": text})

    script = v["LGRD_ENABLE"] is not None
    if script:
        item("Script", "ok" if v["LGRD_ENABLE"] >= 1 else "fail",
             "installed and running" if v["LGRD_ENABLE"] >= 1
             else "installed but LGRD_ENABLE = 0 (switched off)")
    else:
        item("Script", "fail", "LGRD_* parameters not found: script not uploaded, "
             "SCR_ENABLE = 0, or the autopilot was not restarted")

    for name, want, level, why in RECOMMENDED:
        have = v[name]
        if have is None and name in OPTIONAL_PARAMS:
            item(name, "ok", "not on this firmware (older ArduPilot)")
            continue
        if have is None and name in SCRIPT_PARAMS:
            continue                     # the Script row already says it is missing
        good = have is not None and float(have) == float(want)
        item(name, "ok" if good else level,
             f"{_fmt(have)}" + ("" if good else f" (recommended {want}: {why})"))

    have = v["ARMING_CHECK"]
    item("ARMING_CHECK", "ok" if have not in (None, 0) else "warn",
         _fmt(have) + ("" if have not in (None, 0) else f" (keep it non-zero: {ARMING_CHECK_WHY})"))

    # Thrusters go neutral before the takeover, never after it.
    if script and (v["LGRD_NEUTRAL"] is None or v["LGRD_TRAIL_D"] is None):
        item("Script version", "warn", "older script (returns HOME, no path retrace, no "
             "auto-resume): upload the current link_guardian.lua and restart the autopilot")
    elif v["LGRD_NEUTRAL"] is not None and v["LGRD_TIMEOUT"] is not None:
        neutral, timeout = v["LGRD_NEUTRAL"], v["LGRD_TIMEOUT"]
        good = neutral == 0 or neutral < timeout
        item("Neutral hold", "ok" if good else "warn",
             f"LGRD_NEUTRAL {_fmt(neutral)} s, LGRD_TIMEOUT {_fmt(timeout)} s"
             + ("" if good else " - LGRD_NEUTRAL must be below LGRD_TIMEOUT or it never acts"))

    if script:
        item("Set Home", "ok" if v["LGRD_HOME"] is not None else "warn",
             "supported" if v["LGRD_HOME"] is not None else
             "older script: no Set Home, no Guardian Home on the map; upload the current "
             "link_guardian.lua and restart the autopilot")
        item("Safety way back", "ok" if v["LGRD_SAFE"] is not None else "warn",
             "supported" if v["LGRD_SAFE"] is not None else
             "older script: a link loss always retraces the trail; upload the current "
             "link_guardian.lua and restart the autopilot")
        item("Weak-link return", "ok" if v["LGRD_RTH"] is not None else "warn",
             "supported" if v["LGRD_RTH"] is not None else
             "older script: no return on a weak link (only after a loss); upload the "
             "current link_guardian.lua and restart the autopilot")

    # ArduPilot's own failsafe must not beat the guardian to it.
    fs, timeout = v["FS_GCS_TIMEOUT"], v["LGRD_TIMEOUT"]
    if fs is not None and timeout is not None and fs <= timeout:
        item("Backstop order", "warn", f"FS_GCS_TIMEOUT {_fmt(fs)} s <= LGRD_TIMEOUT "
             f"{_fmt(timeout)} s: ArduPilot's RTL would fire first (it cannot drive the "
             "thrusters); Apply settings")

    # The heartbeat identity the script listens for must be MAVROS's.
    try:
        ident = node.mavros_identity()
    except RuntimeError:
        ident = None
    if script:
        want = (int(v["LGRD_SYSID"]), int(v["LGRD_COMPID"]))
        if ident is None:
            item("Laptop identity", "warn",
                 f"could not read MAVROS system_id/component_id; script expects "
                 f"sys {want[0]} comp {want[1]} (MAVROS 2 default: 1 / 191)")
        else:
            match = ident[0] == want[0] and want[1] in (0, ident[1])
            item("Laptop identity", "ok" if match else "fail",
                 f"MAVROS sys {ident[0]} comp {ident[1]}"
                 + ("" if match else f" - script expects sys {want[0]} comp {want[1]}: "
                                     f"set LGRD_SYSID / LGRD_COMPID"))

    ready = all(i["level"] != "fail" for i in items)
    return {"ready": ready, "items": items, "script": script,
            "guardian_on": (v["LGRD_ON"] >= 1) if v["LGRD_ON"] is not None else None,
            "servo1": v["SERVO1_FUNCTION"], "servo3": v["SERVO3_FUNCTION"],
            "timeout": v["LGRD_TIMEOUT"],
            "neutral": v["LGRD_NEUTRAL"],
            "retrace": v["LGRD_TRAIL_D"] is not None,
            "set_home": v["LGRD_HOME"] is not None,
            "rth": v["LGRD_RTH"] is not None,
            "rth_value": v["LGRD_RTH"],
            "armed": bool(node.state and node.state.armed),
            "mode": node.state.mode if node.state else None, "t": time.time()}


def op_setup(node):
    if node.run_running:
        return False, "a run is active - stop it first"
    node.pull_params()
    done, failed = [], []
    for name, want, _level, _why in RECOMMENDED:
        try:
            got = node.set_param(name, want)
            done.append(f"{name}={_fmt(got)}")
        except RuntimeError as e:
            if name in OPTIONAL_PARAMS or (name in SCRIPT_PARAMS and "does not exist" in str(e)):
                continue
            failed.append(f"{name}: {e}")
    detail = "set " + ", ".join(done)
    if failed:
        detail += "; FAILED " + "; ".join(failed)
    return not failed, detail + ". If SCR_ENABLE was 0, restart the autopilot."


def op_guardian_params(node, neutral, timeout):
    """(2026-12-02) Write the boat's delays chosen on the laptop (MCS's "?" window:
    Apply guardian settings), read them back, and make them the reference of Check and
    Apply settings. FS_GCS_TIMEOUT is raised when it would fire before the takeover."""
    problem = reference_problem(neutral, timeout)
    if problem:
        return False, problem
    neutral, timeout = float(neutral), float(timeout)
    if node.run_running:
        return False, "a run is active - stop it first"
    st = node.state
    if st is not None and st.armed and st.mode in AUTONOMOUS_MODES:
        return False, f"the boat is in {st.mode} (the guardian drives?): take back control first"
    node.pull_params()
    v = node.get_params(["LGRD_NEUTRAL", "LGRD_TIMEOUT", "FS_GCS_TIMEOUT"])
    if v["LGRD_NEUTRAL"] is None or v["LGRD_TIMEOUT"] is None:
        return False, ("the script on the autopilot has no LGRD_NEUTRAL / LGRD_TIMEOUT: "
                       "upload the current link_guardian.lua")
    notes = ""
    fs = v["FS_GCS_TIMEOUT"]
    if fs is not None and float(fs) <= timeout:
        want = timeout + FS_MARGIN_S
        got = node.set_param("FS_GCS_TIMEOUT", want)
        notes = f"; FS_GCS_TIMEOUT {_fmt(fs)} -> {_fmt(got)} s (ArduPilot's backstop after it)"
    node.set_param("LGRD_NEUTRAL", neutral)
    node.set_param("LGRD_TIMEOUT", timeout)
    back = node.get_params(["LGRD_NEUTRAL", "LGRD_TIMEOUT"])
    if (back["LGRD_NEUTRAL"] is None or back["LGRD_TIMEOUT"] is None
            or float(back["LGRD_NEUTRAL"]) != neutral or float(back["LGRD_TIMEOUT"]) != timeout):
        return False, (f"read back LGRD_NEUTRAL {_fmt(back['LGRD_NEUTRAL'])}, LGRD_TIMEOUT "
                       f"{_fmt(back['LGRD_TIMEOUT'])}: not what was written")
    set_reference(neutral, timeout)
    return True, (f"written and read back: neutral after {neutral:g} s, takeover after "
                  f"{timeout:g} s{notes}")


def op_flag(node, on):
    got = node.set_param("LGRD_ON", 1 if on else 0)
    ok = (got >= 1) == on
    return ok, f"LGRD_ON = {_fmt(got)}"


def op_reclaim(node, force=False):
    # Take back control. Since 2026-12-02 the current script hands back only on the
    # laptop's order (LGRD_RTH = 3), never at the first heartbeat: order it first. The
    # rest is the fallback (an older script, or ArduPilot's own failsafe in charge).
    # `force` is kept for the CLI and older stations.
    mode = node.param_mode if node.param_mode in ("override", "default") else "override"
    servo = ((RCIN1_PASSTHROUGH, RCIN3_PASSTHROUGH) if mode == "override"
             else (THROTTLE_RIGHT, THROTTLE_LEFT))
    rth = node.get_params(["LGRD_RTH"]).get("LGRD_RTH")
    if rth is not None:
        node.set_param("LGRD_RTH", RTH_HANDBACK)
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            if node.state is not None and node.state.mode == "MANUAL":
                return True, "the script handed control back (MANUAL)"
            time.sleep(0.1)
    node.set_mode("HOLD")
    node.pull_params()
    for name, val in (("SERVO1_FUNCTION", servo[0]), ("SERVO3_FUNCTION", servo[1])):
        got = node.set_param(name, val)
        if int(got) != val:
            return False, f"{name} reads {got}, expected {val}; the boat stays in HOLD"
    node.set_mode("MANUAL")
    return True, (f"control back with the station: HOLD -> SERVO1/3 {servo[0]}/{servo[1]} "
                  f"('{mode}') -> MANUAL")


def safety_points(raw):
    """Validate a way back from MCS: [[lat, lon], ...] -> list of (lat, lon) floats."""
    if not isinstance(raw, list):
        raise TypeError("points must be a list of [lat, lon]")
    pts = []
    for p in raw:
        if not (isinstance(p, (list, tuple)) and len(p) == 2):
            raise ValueError("each point must be [lat, lon]")
        lat, lon = float(p[0]), float(p[1])
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (lat == 0.0 and lon == 0.0):
            raise ValueError(f"bad point {lat}, {lon}")
        pts.append((lat, lon))
    if not SAFE_MIN_POINTS <= len(pts) <= SAFE_MAX_POINTS:
        raise ValueError(f"{len(pts)} points (allowed {SAFE_MIN_POINTS}-{SAFE_MAX_POINTS})")
    return pts


def mission_items(points, home=None):
    """The mission uploaded for a way back: HOME placeholder, then one NAV_WAYPOINT per
    point (altitude 0 relative to HOME). ArduPilot keeps its own HOME in item 0."""
    def wp(lat, lon):
        w = Waypoint()
        w.frame = Waypoint.FRAME_GLOBAL_REL_ALT
        w.command = NAV_WAYPOINT
        w.is_current = False
        w.autocontinue = True
        w.x_lat, w.y_long, w.z_alt = float(lat), float(lon), 0.0
        return w
    items = [wp(*(home or points[0]))]
    items += [wp(lat, lon) for lat, lon in points]
    return items


def mission_matches(waypoints, points):
    """True when the autopilot's mission items 1..N are exactly the way back."""
    if len(waypoints) != len(points) + 1:
        return False
    for w, (lat, lon) in zip(waypoints[1:], points):
        if (w.command != NAV_WAYPOINT or abs(w.x_lat - lat) > SAFE_MATCH_DEG
                or abs(w.y_long - lon) > SAFE_MATCH_DEG):
            return False
    return True


def _script_has_safe(node, pull=False):
    """Does the script on the autopilot know LGRD_SAFE (i.e. support a way back)?"""
    if pull:
        node.pull_params()
    return node.get_params(["LGRD_SAFE"])["LGRD_SAFE"] is not None


def op_safety_upload(node, points, wait_text):
    """Upload and verify the way back, then ask the script to load it.

    ``wait_text(timeout)`` returns the script's answer ("way back N pts ready" or
    "way back invalid: ...") or None. Returns (ok, detail)."""
    if not (_script_has_safe(node) or _script_has_safe(node, pull=True)):
        return False, "the script on the autopilot is too old (no LGRD_SAFE)"
    node.set_param("LGRD_SAFE", 0)           # drop the previous way back first
    home = None
    if node.home is not None:
        home = (node.home.geo.latitude, node.home.geo.longitude)
    req = WaypointPush.Request()
    req.start_index = 0
    req.waypoints = mission_items(points, home)
    res = node.call(node.wp_push_cli, req, timeout=30.0)
    if not res.success:
        return False, f"mission upload refused ({res.wp_transfered} items sent)"
    t0 = time.monotonic()
    res = node.call(node.wp_pull_cli, WaypointPull.Request(), timeout=30.0)
    if not res.success:
        return False, "mission read-back failed"
    end = time.monotonic() + 5.0
    while node.mission_t <= t0 and time.monotonic() < end:
        time.sleep(0.05)
    if node.mission_t <= t0 or not mission_matches(node.mission.waypoints, points):
        return False, "mission read back differs from the way back"
    node.set_param("LGRD_SAFE_N", len(points))
    node.set_param("LGRD_SAFE", 1)
    answer = wait_text(SAFE_READY_TIMEOUT_S)
    if answer is None:
        return False, "the script did not confirm the way back"
    if "ready" not in answer:
        return False, answer.replace("LinkGuard: ", "")
    return True, f"safety way back loaded ({len(points)} pts)"


def op_safety_clear(node):
    if not _script_has_safe(node):
        return True, "no safety way back (older script)"
    node.set_param("LGRD_SAFE", 0)
    return True, "safety way back cleared: a link loss retraces the trail"


def parse_home(text):
    """'LinkGuard: home <lat7> <lon7> on|set|wayback' -> {lat, lon, source}, else None."""
    parts = text.split()
    if len(parts) != 5 or parts[0] != "LinkGuard:" or parts[1] != "home":
        return None
    try:
        lat, lon = int(parts[2]) * 1e-7, int(parts[3]) * 1e-7
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return {"lat": lat, "lon": lon, "source": HOME_SOURCES.get(parts[4], parts[4])}


def _script_has_home(node, pull=False):
    if pull:
        node.pull_params()
    return node.get_params(["LGRD_HOME"])["LGRD_HOME"] is not None


def op_set_home(node, wait_text):
    """Set Home: the Guardian Home = the boat's position now, the trail restarts there.

    ``wait_text(timeout)`` returns the script's next "home ..." / "set home refused ..."
    line or None. Returns (ok, detail, home or None)."""
    if not (_script_has_home(node) or _script_has_home(node, pull=True)):
        return False, "the script on the autopilot is too old (no LGRD_HOME)", None
    node.set_param("LGRD_HOME", HOME_SET)
    answer = wait_text(HOME_TIMEOUT_S)
    if answer is None:
        # The answer line may have been lost on the WiFi: the parameter says what happened.
        state = node.get_params(["LGRD_HOME"])["LGRD_HOME"]
        if state is not None and int(state) == HOME_REFUSED:
            return False, "the script refused Set Home (guardian not ON, or no position)", None
        if state is None or int(state) != 0:
            return False, "the script did not answer Set Home", None
        node.set_param("LGRD_HOME", HOME_REPORT)     # done, line lost: ask for it again
        answer = wait_text(HOME_TIMEOUT_S)
        if answer is None:
            return False, "the script did not confirm Set Home", None
    home = parse_home(answer)
    if home is None:
        return False, answer.replace("LinkGuard: ", ""), None
    if home["source"] != HOME_SOURCES["set"]:
        return False, "the script reports a Guardian Home that was not set now", home
    return True, (f"Guardian Home set here ({home['lat']:.7f}, {home['lon']:.7f}); "
                  "the trail restarts from it"), home


class RthPort:
    """get_params / set_param for the weak-link return, on the node's own rth_* clients
    (the return's thread runs beside the command worker)."""

    def __init__(self, node):
        self.node = node

    def get_params(self, names):
        return self.node.get_params(names, cli=self.node.rth_get_cli)

    def set_param(self, name, value):
        return self.node.set_param(name, value, get_cli=self.node.rth_get_cli,
                                   set_cli=self.node.rth_set_cli)


def _strip(text):
    return text.replace("LinkGuard: ", "")


def op_rth(port, on, wait_text, still_wanted=lambda: True, hb_ok=lambda: True,
           deadline_s=RTH_DEADLINE_S, retry_s=RTH_RETRY_S, off_value=RTH_HANDBACK):
    """The weak-link return (2026-12-02). ``on``: ask the script to take over now
    (LGRD_RTH = 1; it answers "weak link - returning (laptop)" and 2, or "return
    refused: ..." and -1). Off: give control back (``off_value`` LGRD_RTH = 3; the
    script answers "control back - laptop order", or "... nothing to hand back", and
    0), or (2026-12-03) the E-STOP, ``off_value`` 4: latched, handed back if in charge
    ("E-STOP - control back" / "E-STOP kept", and 0).

    Retried every ``retry_s`` until ``deadline_s`` (a write may be lost on a weak link;
    a repeated 1 makes the script repeat its line). ``still_wanted()`` False stops at
    once (a newer order). A start is attempted only while ``hb_ok()`` (the autopilot heard
    recently: with the link gone the script's own timers act anyway). ``wait_text(t)``
    returns the script's next weak-link line or None. Returns (ok, detail); detail "superseded" when
    ``still_wanted()`` turned False."""
    end = time.monotonic() + deadline_s
    last = "no attempt"
    while True:
        if not still_wanted():
            return False, "superseded"
        try:
            if port.get_params(["LGRD_RTH"])["LGRD_RTH"] is None:
                return False, "the script on the autopilot is too old (no LGRD_RTH)"
            if on and not hb_ok():
                last = "no heartbeat from the autopilot (the guardian's own timers apply)"
            elif on:
                port.set_param("LGRD_RTH", RTH_REQ)
                answer = wait_text(RTH_ANSWER_S)
                if answer is not None and "returning" in answer:
                    return True, _strip(answer)
                if answer is not None and "refused" in answer:
                    return False, _strip(answer)
                last = "the script did not answer"
            else:
                port.set_param("LGRD_RTH", off_value)
                answer = wait_text(RTH_ANSWER_S)
                if answer is not None and ("control back" in answer or "E-STOP" in answer):
                    return True, _strip(answer)
                got = port.get_params(["LGRD_RTH"])["LGRD_RTH"]
                if got is not None and int(got) == RTH_NONE:      # its line was lost
                    return True, "LGRD_RTH back to 0: control with the station"
                last = f"the script did not answer (LGRD_RTH reads {_fmt(got)})"
        except RuntimeError as e:
            last = str(e)
        if time.monotonic() + retry_s > end:
            return False, last
        time.sleep(retry_s)


# ======================================================================
#  CLI commands
# ======================================================================

def _need_connection(node, quiet=False):
    if not node.wait_connected():
        if not quiet:
            print("✗ MAVROS is not connected to the autopilot. Start the BlueBoat launch first.")
        return False
    return True


def cmd_check(node, args):
    if not _need_connection(node, quiet=args.json):
        if args.json:
            print(json.dumps({"ready": False, "error": "not connected"}))
        return 1
    rep = op_check(node)
    if args.json:
        print(json.dumps(rep))
        return 0 if rep["ready"] else 1
    marks = {"ok": "✓", "warn": "!", "fail": "✗"}
    print(f"autopilot: {'ARMED' if rep['armed'] else 'disarmed'}, mode {rep['mode']}, "
          f"guardian flag LGRD_ON = {rep['guardian_on']}")
    for it in rep["items"]:
        print(f"  {marks[it['level']]} {it['name']:16s} {it['text']}")
    print("\nRESULT:", "READY" if rep["ready"] else "NOT READY - see ✗ above")
    return 0 if rep["ready"] else 1


def cmd_simple(op):
    def run(node, args):
        if not _need_connection(node):
            return 1
        ok, detail = op(node, args)
        print(("✓ " if ok else "✗ ") + detail)
        return 0 if ok else 1
    return run


# ======================================================================
#  watch: the session companion started by MCS
# ======================================================================

class Watch:
    ENSURE_PERIOD_S = 5.0

    def __init__(self, node):
        self.node = node
        self.log = node.get_logger()
        self.want_on = True            # the guardian is ON by default in every session
        self.guardian_on = None        # last value the autopilot confirmed
        self.check = None              # last op_check report
        self.busy = None               # operator command being executed
        self.running_job = None        # any job being executed (ensure included)
        self.ack = None
        # The Guardian Home the script announced: {lat, lon, source} or None.
        self.guardian_home = None
        self.home_text = queue.Queue()     # the script's "home ..." answers
        self.next_home_report = 0.0
        self.was_armed = False
        self.was_connected = False
        self.last_mode = None
        self.next_ensure = 0.0
        self.pending_home_req = None
        # (2026-12-06) A way back left loaded on the autopilot by an earlier session (Turn
        # Off Connection with Keep ON keeps it, owner) is cleared once by this companion.
        self.leftover_checked = False
        # Safety way back of the current run: what MCS asked for, and where it stands.
        self.want_safety = None        # {"points": [...], "run": name} or None
        self.safety = {"state": "none", "n": 0, "run": None, "detail": ""}
        self.safety_text = queue.Queue()   # the script's "way back ..." messages
        self.jobs = queue.Queue()
        # Weak-link return (2026-12-02): MCS's latest order and where it stands. Its own
        # thread (rth_worker), never the job queue: a way-back upload or a check can hold
        # the worker for over a minute.
        self.want_rth = False
        self.rth_seq = None
        # What "off" writes: RTH_HANDBACK (Take back control, Turn OFF, rth_stop) or
        # RTH_ESTOP (rth_estop, 2026-12-03).
        self.rth_off = RTH_HANDBACK
        self.rth = {"state": "idle", "detail": "", "seq": None}
        self.rth_text = queue.Queue()      # the script's weak-link lines
        self.rth_wake = threading.Event()
        # The Base Station router's view of the link (started by run(), never here).
        self.radio = None
        node.on_command = self._on_command
        node.on_text = self._on_text

    # -- inputs from the executor thread --
    def _on_command(self, cmd):
        if cmd.get("cmd") in ("rth_start", "rth_stop", "rth_estop"):
            # The latest order wins at once (a stop aborts a start still retrying).
            self.want_rth = cmd["cmd"] == "rth_start"
            self.rth_off = self._estop_value() if cmd["cmd"] == "rth_estop" else RTH_HANDBACK
            self.rth_seq = cmd.get("seq")
            self.rth_wake.set()
            return
        self.jobs.put(cmd)

    def _estop_value(self):
        """LGRD_RTH for MCS's E-STOP: 4 on a script that sends its alive signal (the
        2026-12-03 one), else the hand-back 3 (an older script knows no 4)."""
        return RTH_ESTOP if self.node.beacon_t is not None else RTH_HANDBACK

    def _on_text(self, text):
        self.log.warning(f"[boat] {text}")
        if text.startswith("LinkGuard: loaded"):
            # The autopilot (re)booted: the script reset LGRD_ON and LGRD_SAFE - set them
            # again now (the way back is uploaded again by the next ensure).
            self.next_ensure = 0.0
            if self.want_safety is not None:
                self._set_safety("loading", "autopilot restarted: loading it again")
            if self.want_rth:          # it reset LGRD_RTH too: ask again
                self.rth["state"] = "starting"
                self.rth_wake.set()
        if text.startswith(RTH_LINE_PREFIXES):
            self.rth_text.put(text)
            self._rth_line(text)
        if text.startswith("LinkGuard: way back") and "cleared" not in text:
            self.safety_text.put(text)
        # The Guardian Home (2026-11-26).
        if text.startswith(("LinkGuard: loaded", "LinkGuard: ON,")):
            self.guardian_home = None          # a new trail: its Home is announced next
        home = parse_home(text)
        if home is not None:
            self.guardian_home = home
            self.home_text.put(text)
        elif text == "LinkGuard: home none" or text.startswith("LinkGuard: set home refused"):
            if text == "LinkGuard: home none":
                self.guardian_home = None
            self.home_text.put(text)

    # -- weak-link return --
    def _rth_line(self, text):
        """The script's weak-link lines also move the reported state (a line may arrive
        while no order is being executed: a reboot, an operator stop)."""
        if "weak link - returning" in text and self.want_rth:
            self.rth.update(state="returning", detail=_strip(text))
        elif ("return over" in text or "control back" in text or "E-STOP" in text
              or "laptop took the thrusters" in text) and not self.want_rth:
            self.rth.update(state="idle", detail=_strip(text))
        elif "stopped by operator" in text or "laptop back - press" in text:
            self.rth.update(detail=_strip(text))

    def _wait_rth_text(self, timeout):
        try:
            return self.rth_text.get(timeout=timeout)
        except queue.Empty:
            return None

    def rth_worker(self, port=None):
        port = port or RthPort(self.node)
        done = (False, None)                 # (want, seq) of the last order carried out
        while True:
            self.rth_wake.wait(timeout=1.0)
            self.rth_wake.clear()
            want, seq, off = self.want_rth, self.rth_seq, self.rth_off
            if (want, seq) == done and not (want and self.rth["state"] == "starting"):
                continue
            self.rth.update(state="starting" if want else "stopping", detail="", seq=seq)
            while not self.rth_text.empty():     # stale lines
                self.rth_text.get_nowait()
            try:
                ok, detail = op_rth(
                    port, want, self._wait_rth_text,
                    still_wanted=lambda w=want, q=seq: (self.want_rth, self.rth_seq) == (w, q),
                    hb_ok=self.node.hb_fresh, off_value=off)
            except Exception as e:  # noqa: BLE001 - any failure is reported to the station
                ok, detail = False, str(e)
            if detail == "superseded":
                self.rth_wake.set()             # carry out the newer order now
                continue
            if want:
                state = "returning" if ok else ("refused" if "refused" in detail else "failed")
            else:
                state = "idle" if ok else "failed"
            self.rth.update(state=state, detail=detail, seq=seq)
            # One call site per severity: rclpy refuses a severity change at the
            # same line (ValueError), which would kill this worker (2026-12-01).
            line = f"weak-link return {'start' if want else 'stop'}: {detail}"
            if ok:
                self.log.info(line)
            else:
                self.log.error(line)
            done = (want, seq)

    def _rth_active(self):
        return self.want_rth or self.rth["state"] in ("starting", "returning", "stopping")

    def _cancel_rth(self, why, timeout=6.0):
        """Take back control / OFF: order the hand-back (LGRD_RTH = 3; since 2026-12-02
        the script hands back only then, a link-loss takeover included) through the
        return's own thread. True when the script answered (or has no LGRD_RTH: nothing
        to order)."""
        if not (self.check or {}).get("rth"):
            return True
        seq = f"{why}-{time.monotonic():.3f}"
        self.want_rth = False
        self.rth_off = RTH_HANDBACK
        self.rth_seq = seq
        self.rth_wake.set()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.rth["state"] in ("idle", "failed") and self.rth.get("seq") == seq:
                return self.rth["state"] == "idle"
            time.sleep(0.1)
        return False

    def _wait_home_text(self, timeout):
        try:
            return self.home_text.get(timeout=timeout)
        except queue.Empty:
            return None

    def _set_safety(self, state, detail):
        ws = self.want_safety
        self.safety = {"state": state, "n": len(ws["points"]) if ws else 0,
                       "run": ws["run"] if ws else None, "detail": detail}

    def _wait_safety_text(self, timeout):
        try:
            return self.safety_text.get(timeout=timeout)
        except queue.Empty:
            return None

    def _safety_load(self):
        while not self.safety_text.empty():      # stale answers from an older load
            self.safety_text.get_nowait()
        self._set_safety("loading", "uploading")
        try:
            ok, detail = op_safety_upload(self.node, self.want_safety["points"],
                                          self._wait_safety_text)
        except RuntimeError as e:
            ok, detail = False, str(e)
        self._set_safety("ready" if ok else "failed", detail)
        return ok, detail

    # -- worker: one job at a time --
    def worker(self):
        while True:
            job = self.jobs.get()
            name = job.get("cmd")
            self.running_job = name
            self.busy = name if name != "ensure" else None
            try:
                ok, detail = self._run(job)
            except Exception as e:  # noqa: BLE001 - any failure is reported to the station
                ok, detail = False, str(e)
            if name == "ensure":
                # Internal keep-alive: never overwrites the answer to an
                # operator command, and only failures are worth a log line.
                if not ok:
                    self.log.warning(f"keeping the guardian {'ON' if self.want_on else 'OFF'}: {detail}",
                                  throttle_duration_sec=30.0)
            else:
                self.ack = {"seq": job.get("seq"), "cmd": name, "ok": ok, "detail": detail,
                            "t": time.time()}
                # One call site per severity: rclpy refuses a severity change at the
                # same line (ValueError), which killed this worker (2026-12-01).
                if ok:
                    self.log.info(f"{name}: {detail}")
                else:
                    self.log.error(f"{name}: {detail}")
            self.busy = None
            self.running_job = None

    def _run(self, job):
        n = self.node
        name = job["cmd"]
        if name in ("ensure", "check", "setup", "on", "off", "reclaim", "safety_load",
                    "safety_clear", "set_home", "guardian_params") and not n.connected:
            if name == "safety_load":
                self._set_safety("failed", "autopilot not connected")
            return False, "autopilot not connected"
        if name == "safety_load":
            try:
                points = safety_points(job.get("points"))
            except (TypeError, ValueError) as e:
                self.want_safety = None
                self._set_safety("failed", f"bad way back: {e}")
                return False, self.safety["detail"]
            self.want_safety = {"points": points, "run": str(job.get("run") or "")}
            return self._safety_load()
        if name == "safety_clear":
            # Sent by MCS at STOP RUN (the only way a run ends, and every MCS path that
            # ends a session stops the run first).
            self.want_safety = None
            self._set_safety("none", "")
            return op_safety_clear(n)
        if name == "ensure":
            return self._ensure()
        if name == "check":
            self.check = op_check(n)
            return self.check["ready"], "READY" if self.check["ready"] else "NOT READY"
        if name == "setup":
            ok, detail = op_setup(n)
            self.check = op_check(n, pull=False)
            return ok, detail
        if name == "guardian_params":
            ok, detail = op_guardian_params(n, job.get("neutral"), job.get("timeout"))
            self.check = op_check(n, pull=False)
            return ok, detail
        if name == "off":
            # Control back first (the script also hands back at OFF).
            self._cancel_rth("off", timeout=3.0)
        if name in ("on", "off"):
            self.want_on = name == "on"
            ok, detail = op_flag(n, self.want_on)
            self.guardian_on = self.want_on if ok else self.guardian_on
            return ok, detail
        if name == "reclaim":
            # Take back control (2026-12-02: with Turn OFF, the only hand-back): ordered
            # through the return's thread (LGRD_RTH = 3); op_reclaim is the fallback (an
            # older script, ArduPilot's own failsafe in charge).
            if (self.check or {}).get("rth") and self._cancel_rth("reclaim"):
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    if n.state is not None and n.state.mode == "MANUAL":
                        return True, self.rth.get("detail") or "control back (MANUAL)"
                    time.sleep(0.1)
            return op_reclaim(n, force=bool(job.get("force")))
        if name == "set_home":
            while not self.home_text.empty():      # stale lines
                self.home_text.get_nowait()
            ok, detail, home = op_set_home(n, self._wait_home_text)
            if home is not None:
                self.guardian_home = home
            return ok, detail
        return False, f"unknown command '{name}'"

    def _ensure(self):
        """Keep the autopilot's session flag equal to what the operator wants."""
        if self.check is None:
            self.check = op_check(self.node)
        if not self.check["script"]:
            self.guardian_on = None
            return False, "script not installed"
        ok, detail = op_flag(self.node, self.want_on)
        if ok:
            if self.guardian_on != self.want_on:
                self.log.info(f"guardian {'ON' if self.want_on else 'OFF'} ({detail})")
            self.guardian_on = self.want_on
        # (2026-12-06) A previous session's way back (Keep ON): cleared once, when the
        # guardian no longer drives the boat (its route is the script's own copy anyway).
        if ok and not self.leftover_checked:
            _ok, ldetail = self._clear_leftover_safety()
            if ldetail:
                self.log.info(f"safety way back: {ldetail}")
        # The way back after an autopilot restart (the script reset LGRD_SAFE to 0).
        if ok and self.want_safety is not None and self.safety["state"] == "loading":
            _ok, sdetail = self._safety_load()
            self.log.info(f"safety way back: {sdetail}")
        # The Guardian Home not known here (this companion restarted, or its line was
        # lost): ask the script for it, at most every 30 s.
        if (ok and self.want_on and self.guardian_home is None and self.check.get("set_home")
                and time.monotonic() >= self.next_home_report):
            self.next_home_report = time.monotonic() + 30.0
            self.node.set_param("LGRD_HOME", HOME_REPORT)
        return ok, detail

    def _clear_leftover_safety(self):
        """(2026-12-06) Turn Off Connection with Keep ON leaves the run's way back loaded
        (owner: the boat must stay at its end). The next session's companion clears it,
        once, before this session's first run, so a later loss never follows a way back
        the map does not show; the Guardian Home is already at its end if the boat got
        there. Returns (done, detail); detail "" when there was nothing to clear."""
        st = self.node.state
        if self.want_safety is not None:
            self.leftover_checked = True       # this session loaded its own
            return True, ""
        if st is not None and st.armed and st.mode in AUTONOMOUS_MODES:
            return False, ""                   # the guardian drives: later
        self.leftover_checked = True
        if not _script_has_safe(self.node):
            return True, ""
        cur = self.node.get_params(["LGRD_SAFE"]).get("LGRD_SAFE")
        if cur is None or int(cur) == 0:
            return True, ""
        self.node.set_param("LGRD_SAFE", 0)
        return True, ("a previous session's way back was still loaded (Keep ON): cleared; "
                      "a link loss retraces the trail to the Guardian Home")

    # -- main loop --
    def run(self):
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.rth_worker, daemon=True).start()
        try:
            ref = reference_from_env()
        except ValueError as e:
            ref = None
            self.log.error(f"the laptop's guardian delays ignored: {e}")
        if ref is not None:
            set_reference(*ref)
            self.log.info(f"Guardian delays chosen on the laptop: neutral {ref[0]:g} s, "
                          f"takeover {ref[1]:g} s (Check / Apply settings).")
        self.radio = link_radio.poller_from_env()
        if self.radio is not None:
            self.radio.start()
            self.log.info(f"Reading the WiFi link from the Base Station router "
                          f"{self.radio.api.host}:{self.radio.api.port}.")
        self.log.info("Guardian companion running (guardian ON by default).")
        last_status = 0.0
        while rclpy.ok():
            self.tick()
            if time.monotonic() - last_status >= 1.0:
                last_status = time.monotonic()
                self.publish_status()
            time.sleep(0.2)

    def tick(self):
        n, log, now = self.node, self.log, time.monotonic()
        st = n.state
        if st is None:
            return

        if st.connected and not self.was_connected:
            log.info("Autopilot connected: checking the guardian and switching it ON.")
            self.check = None
            self.next_ensure = 0.0
        if not st.connected and self.was_connected:
            log.error("LINK TO THE BOAT LOST. If the guardian is ON, the boat retraces its "
                      "path after LGRD_TIMEOUT s on its own (never after an E-STOP), until "
                      "Take back control once the link is back.")
        self.was_connected = st.connected

        # Keep the flag set (cheap, idempotent; also covers an autopilot reboot).
        if (st.connected and now >= self.next_ensure and self.running_job is None
                and self.jobs.empty()):
            self.next_ensure = now + self.ENSURE_PERIOD_S
            self.jobs.put({"cmd": "ensure"})

        # Arming: ArduPilot may move its HOME (the script puts it back on the Guardian
        # Home); refresh MAVROS's copy for an older script's HOME row.
        if st.armed and not self.was_armed:
            self.pending_home_req = now + 2.0
        if not st.armed and self.was_armed:
            log.warning("Autopilot disarmed (E-STOP?). The guardian stays ON but never "
                        "re-arms a boat the operator disarmed (Arm again re-arms it).")
        self.was_armed = st.armed

        if self.pending_home_req and now >= self.pending_home_req and st.connected:
            self.pending_home_req = None
            if n.home_req_cli.service_is_ready():
                n.home_req_cli.call_async(Trigger.Request())

        # (Until 2026-11-26 HOME was moved here to each run start and back. The Guardian
        # Home now moves only with Set Home, and the script owns it.)

        if st.mode != self.last_mode:
            if st.mode in AUTONOMOUS_MODES and st.connected and self.want_rth:
                log.warning(f"Boat is in {st.mode}: weak-link return (this laptop's order); "
                            "it drives home until Take back control.")
            elif st.mode in AUTONOMOUS_MODES and st.connected and self.busy != "reclaim":
                log.error(f"Boat is in {st.mode}: the guardian (or an ArduPilot failsafe) "
                          "is in control. It keeps driving home until Take back control "
                          "(since 2026-12-02 it no longer hands back by itself).")
            self.last_mode = st.mode

    def publish_status(self):
        n, st = self.node, self.node.state
        # The Guardian Home (where a link loss brings the boat back). An older script
        # announces none: ArduPilot's HOME then, as before.
        home = self.guardian_home
        if (home is None and n.home is not None
                and not (self.check or {}).get("set_home")):
            home = {"lat": n.home.geo.latitude, "lon": n.home.geo.longitude,
                    "source": "autopilot HOME"}
        msg = String()
        msg.data = json.dumps({
            "connected": bool(st and st.connected),
            "armed": bool(st and st.armed),
            "mode": st.mode if st else None,
            "want_on": self.want_on,
            "guardian_on": self.guardian_on,
            "check": self.check,
            "home": home,
            "run_running": n.run_running,
            "messages": list(n.messages),
            "busy": self.busy,
            "ack": self.ack,
            "safety": self.safety,
            # 2026-12-02: the link as the Base Station router sees it, and the weak-link
            # return (raw values; MCS classifies and decides).
            "link": self.link_report(),
            "rth": dict(self.rth, want=self.want_rth),
            # 2026-12-03: the script's alive signal (its silence: the boat NOT protected).
            "script": n.script_report(),
        })
        n.status_pub.publish(msg)

    def link_report(self):
        rep = (self.radio.snapshot() if self.radio is not None
               else {"state": link_radio.OFF, "dbm": None, "clients": 0, "mac": "",
                     "warning": "", "detail": "router not polled", "age_s": None})
        age = self.node.hb_age()
        rep["hb_age"] = None if age is None else round(age, 2)
        return rep


def cmd_set_home(node, args):
    if not _need_connection(node):
        return 1
    lines = queue.Queue()
    node.on_text = lambda text: lines.put(text) if (
        parse_home(text) or text.startswith(("LinkGuard: home none",
                                             "LinkGuard: set home refused"))) else None

    def wait(timeout):
        try:
            return lines.get(timeout=timeout)
        except queue.Empty:
            return None
    ok, detail, _home = op_set_home(node, wait)
    print(("✓ " if ok else "✗ ") + detail)
    return 0 if ok else 1


def cmd_watch(node, args):
    Watch(node).run()
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="read-only readiness check")
    p.add_argument("--json", action="store_true", help="one JSON object on stdout")
    sub.add_parser("setup", help="write the recommended failsafe parameters")
    sub.add_parser("on", help="guardian ON (LGRD_ON = 1)")
    sub.add_parser("off", help="guardian OFF (LGRD_ON = 0)")
    p = sub.add_parser("reclaim", help="take control back after a guardian return")
    p.add_argument("--force", action="store_true", help="even if a run is still active")
    sub.add_parser("set-home", help="Guardian Home = the boat's position now")
    sub.add_parser("watch", help="session companion (started by MCS)")
    args = ap.parse_args()

    commands = {
        "check": cmd_check,
        "setup": cmd_simple(lambda n, a: op_setup(n)),
        "on": cmd_simple(lambda n, a: op_flag(n, True)),
        "off": cmd_simple(lambda n, a: op_flag(n, False)),
        "reclaim": cmd_simple(lambda n, a: op_reclaim(n, force=a.force)),
        "set-home": cmd_set_home,
        "watch": cmd_watch,
    }
    rclpy.init()
    node = Guardian()
    try:
        rc = commands[args.cmd](node, args)
    except KeyboardInterrupt:
        rc = 0
    except RuntimeError as e:
        print(f"✗ {e}")
        rc = 1
    finally:
        node.shutdown()
        if rclpy.ok():
            rclpy.shutdown()
    sys.exit(rc)


if __name__ == "__main__":
    # Started from a shell without the pin: restart once with it, so that
    # check_ros_isolation.py (which reads the environment at start) sees it.
    try:
        with open("/proc/self/environ", "rb") as _f:
            _pinned = b"ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST" in _f.read().split(b"\0")
    except OSError:
        _pinned = True
    if not _pinned:
        os.execv(sys.executable, [sys.executable] + sys.orig_argv[1:])
    main()
