# Link Guardian — keeps the boat safe when the laptop link fails

## To try next field day

**First:** upload the new `autopilot/link_guardian.lua` and restart the autopilot (§3, *Update the
script*).

**Setup at the dock:** props off. Open QGroundControl → *MAVLink Inspector* →
`SERVO_OUTPUT_RAW` to see the two motor outputs (1500 = stopped). "Cut the link" = switch the Base
Station off.

| # | Test | How | Expect |
|---|---|---|---|
| 1 | Ready | Start a session | GUARDIAN box: **ON**, Setup **READY · script alive**. SIGNAL STRENGTH box shows the signal, *Auto-return armed* |
| 2 | Short cut | Start a run, cut the link **5 s** | Nothing happens, the run goes on |
| 3 | Medium cut | Cut **12 s** | Motors stop at 7 s. Link back: the run goes on by itself |
| 4 | Full loss | Cut **25 s**, then switch back on | 7 s: motors stop. 15 s: the boat drives home by itself. Link back: it **keeps going home**. 5 s later: green banner + sound. Press **Take back control**: the boat stops where it is, run paused. **Continue Original Mission** resumes it |
| 5 | Arrives home | As 4, but don't press anything | The boat goes back along its path and **holds at the green Guardian Home point** |
| 6 | Safety way back | Run a pattern with a drawn way back, cut 25 s | The boat goes to the nearest point of the way back, follows it, holds at its end |
| 7 | Set Home | Press **Set Home**, move 20 m away, cut 25 s | The boat comes back to that exact point and holds there |
| 8 | E-STOP, then loss | Press **E-STOP**, cut 25 s | The boat **stays stopped**: never re-armed, both outputs 1500. To go on: link back, **Release E-STOP**, **Arm again** |
| 9 | E-STOP while it drives home | Cut 20 s, switch back on, press **E-STOP** while it drives home | The boat stops, you have control back. **Arm again** is greyed until then |
| 10 | Weak signal | SIGNAL STRENGTH box **?** → set GOOD −20, FAIR −30, WEAK −40 → Apply. Start a run | Red banner + sound, red area on the map. 5 s later the boat heads home by itself. **Take back control** stops it. Then **Defaults** → Apply |
| 11 | Laptop software crash | In a terminal: `pkill -f robot_interface.py` | Both outputs go to 1500 within 2 s. Restart the session after |
| 12 | Script stopped | Set `SCR_ENABLE = 0`, restart the autopilot | GUARDIAN box turns red: **SCRIPT STOPPED**. Set it back to 1 and restart |
| 13 | On the water | Props on, drive slowly away from the Base Station until the signal is BAD | The boat comes back by itself. **Note the dBm where the link really drops** (it sets the warning levels) |
| 14 | Way back, then stay (2026-12-06) | Run a pattern with a drawn way back, cut 25 s, wait until it holds | It holds at the **way back's last point**, never goes on to the old Guardian Home. The green Guardian Home point moves there (HOME row: *safety way back end*) |
| 15 | End Connection, Keep ON, with a way back | During that run: **Turn Off Connection** → **Keep ON** | 15 s later the boat follows the way back and holds at its end |
| 16 | New session during a takeover | After 14 or 15, start a new session while the boat is driving or holding | Banner *CONNECTED — the guardian handed the boat back*: the boat holds where it is, motors on, arrows and Manual Target work at once. No E-STOP needed |
| 17 | Any command takes back | Cut 20 s (takeover), switch back on, then just press an **arrow key** (or click a Manual Target) | Green *CONNECTED* banner at once; the boat obeys the arrows within a few seconds (*control back - laptop order*) |
| 18 | Link back = green at once | Any cut, switch back on | SIGNAL STRENGTH **Link** row *CONNECTED — stable* and the red banner gone as soon as the heartbeat is back; a WEAK signal is amber *still controllable* |
| 19 | Arm again during a run (2026-12-06) | During a run: **E-STOP**, **Release E-STOP**, **Arm again** | The boat holds where it is (Manual Target), a few seconds out of override, then armed (GUARDIAN *ON — armed*); **Continue Original Mission** resumes the run; the run's CSV goes on |

Anything different from *Expect*: write down the time and the GUARDIAN box messages, and keep
the session's log.

All our software runs on the laptop and steers the boat over the Base Station WiFi. If that link
drops, nothing steers the boat and it keeps its last thrust. The Link Guardian stops that from
happening. It has two parts:

- `autopilot/link_guardian.lua`, a script installed once on the boat's autopilot (ArduPilot);
- `laptop/guardian.py`, its helper on the laptop, started by MCS with every real-robot session.

It is **ON by default in every real-robot session**, shown in the **GUARDIAN** box of MCS.
Every detail (all settings, tests, troubleshooting): **[docs.md](docs.md)**.

**Status:** the return after a link loss has been tested on the real boat. The weak-link return,
Take back control and the 7 s neutral delay (2026-12-02), the safety fixes of 2026-12-03 (E-STOP
kept, thrust-stream watch, alive signal) and the field-test fixes of 2026-12-06 (way back end kept,
any command takes back, a new session gets the boat at once, "connected" said at once) have only
passed offline tests so far.

## 1. The idea

The autopilot listens for the laptop's heartbeat (one per second). If it stops hearing it, it
first stops the thrusters, then drives the boat home by itself. MCS also watches the WiFi signal
and sends the boat home *before* the link breaks. You get the boat back with one button.

## 2. The safety measures

### When the laptop goes silent (link lost)

| Time without the laptop | What happens |
|---|---|
| 0 – 7 s | Nothing yet: the thrusters keep the last command (short WiFi gaps do not stop the boat). |
| **7 s** | **Thrusters to zero.** The boat drifts to a stop. If the laptop comes back now, it simply drives again. |
| **15 s** | **The autopilot takes over** and drives the boat home (see *Where the boat goes*). It arms itself if the session could not arm it — **never after an E-STOP** (the boat then stays disarmed, thrusters at zero). |
| home reached | **The boat holds its position there** (LOITER) and waits. |
| 20 s | ArduPilot's own failsafe switches to RTL. It is **no backstop**: while the thrusters are on the laptop's mapping it can neither move nor stop them. The script is the only protection; MCS shows whether it is alive (*SCRIPT STOPPED* otherwise). |

### Before the link breaks (weak-link return)

The laptop reads the boat's WiFi signal from the Base Station router once a second. MCS shows it in
the **SIGNAL STRENGTH** box (top-left of the map).

| Signal | What happens |
|---|---|
| GOOD / FAIR (better than −75 dBm) | Nothing. |
| **WEAK** (−75 to −82 dBm) | An amber banner (*still connected and controllable*) and a sound; the map paints where the link was weak. |
| **BAD** (below −82 dBm) **for 5 s** | **The boat comes home now**, while the link still works: MCS pauses the run, stops the motors, and the guardian drives the boat home exactly as after a loss. |
| Boat gone from the router, or no heartbeat | Warning only. The loss timers above do the rest. |

These dBm thresholds are a rule of thumb, not yet checked on our boat. You can change them in the
SIGNAL STRENGTH box's **?** window.

### Where the boat goes

- **During a run with a safety way back** (a return route drawn on a GPS-anchored pattern in the
  Pattern Designer): straight to the closest point of that route, along it, and it holds at its
  last point. **It stays there** (2026-12-06): that point becomes the Guardian Home, so a later
  loss brings the boat back to it too. **Turn Off Connection → Keep ON** keeps the way back on
  the boat for the takeover that follows (the next session clears it).
- **Otherwise:** back along the path it actually drove (a point every 2 m), to the **Guardian
  Home**, and holds there. The Guardian Home is where the guardian came ON, or wherever you pressed
  **Set Home**. It is the green point on the MCS map.
- **No path recorded:** straight to HOME (the same point).

### Getting control back

The guardian **never gives the boat back by itself**, even when the link is perfect again. As soon
as the boat is heard again, MCS says so (green *CONNECTED* banner, a sound; 2026-12-06). Then
**any command takes control back at once** (owner, 2026-12-06):

- an **arrow key**, a **Manual Target** click or **Continue Original Mission**: the guardian gives
  the boat back and your command drives it;
- **Take back control** (one press): the boat stops where it is, the run stays paused, the motors
  come back on. Press **Continue Original Mission** to go on;
- **Turn OFF** in the GUARDIAN box does the same.

If nobody does anything, the boat finishes the way home and waits there (LOITER).

**A new session while the guardian drives** (after Turn Off Connection → Keep ON, or an MCS
restart): the session takes the thrusters at connection and the guardian stands down. MCS then
holds the boat where it is with the motors on and tells you (*CONNECTED — the guardian handed the
boat back*): no E-STOP / Release / Override dance any more.

### The operator always wins

- A boat you disarmed (E-STOP) while the laptop is connected is never re-armed by the guardian,
  **not even after a link loss**: it stays disarmed, thrusters at zero, until you press **Arm
  again**.
- No weak-link return while the boat is disarmed or an E-STOP is active.
- An E-STOP during a return, or while the guardian drives the boat home after a link loss, ends
  it: the guardian gives the boat back and the boat stays stopped.
- **Arm again** is greyed while the guardian drives the boat (Take back control first). If the
  laptop takes the thrusters back anyway, the guardian stands down and watches again.

### When the laptop software fails (2026-12-03)

- **The laptop is heard but no longer sends thrust** (its `robot_interface` crashed or hangs,
  MAVROS alive): **thrusters to zero after 2 s**, released when the thrust stream comes back.
- **The script itself stops** on the autopilot: the GUARDIAN box turns red, *SCRIPT STOPPED —
  the boat is NOT protected*. Restart the autopilot.

### What it cannot do

- The first 7 s after a sudden total loss (Base Station power cut, laptop crash) still keep the
  last thrust: about 3.5 m at 0.5 m/s.
- It needs a GPS fix and passing pre-arm checks to drive. Without them it waits, stopped and
  drifting, and keeps retrying.
- An autopilot restart forgets the recorded path (the safety way back is reloaded by the laptop).
- With the guardian OFF, or the script stopped, nothing stops the boat.

## 3. Setup

### Install (once)

On the shore, with the props off or the boat out of the water.

1. Start a real-robot session in MCS. The GUARDIAN box says *NOT INSTALLED*. That is expected.
2. Press **Apply settings** in the GUARDIAN box. This turns on Lua scripting on the autopilot and
   sets ArduPilot's own failsafe as a backstop.
3. **Turn Off Connection**, then restart the autopilot: BlueOS (`http://192.168.2.2`) →
   *Autopilot Firmware* → *Restart Autopilot*.
4. Upload the script: BlueOS → *File Browser* → copy `autopilot/link_guardian.lua` into the
   `scripts` folder. Try `ardupilot_logs/firmware/scripts/` first. On older BlueOS versions it is
   `configs/ardupilot-manager/firmware/scripts/`.
5. Restart the autopilot again.
6. Start a session and press **Apply settings** once more. The box must show
   **ON — retraces its path after 15 s without this laptop** and Setup **READY**.
7. For the weak-link return, give MCS the Base Station router's login (user `admin`, password
   `admin`). Create `~/.config/blueboat_mcs/config.json` on the laptop with:
   ```json
   {"link": {"router_password": "admin"}}
   ```
   then restart the MCS session (the password is read when a session starts). Without it the
   SIGNAL STRENGTH box says **NO DATA** (Router row: *router login refused*). With it, the box shows
   the signal, e.g. *-57 dBm · 86 % · GOOD*. To test the password alone:
   `python3 link_guardian/laptop/link_radio.py --password admin`.

If the box still says *NOT INSTALLED*, see the troubleshooting table in [docs.md](docs.md) §8.

### Update the script

Whenever `link_guardian.lua` changes (after a `git pull`, for example):

1. Check it on the laptop first, without the boat:
   ```bash
   python3 -m venv /tmp/luavenv && /tmp/luavenv/bin/pip install lupa      # once
   /tmp/luavenv/bin/python link_guardian/test/lua_harness.py              # must end with ALL SCENARIOS PASSED
   ```
   The first line it prints checks that ArduPilot will accept the script (at most 100 variables).
   ArduPilot silently refuses a script over that limit, and the box then says *NOT INSTALLED*.
2. Upload the new file over the old one (install step 4).
3. Restart the autopilot.
4. Start a session and press **Apply settings**. This also writes any new default, such as the
   7 s neutral delay. The box must show **ON** and Setup **READY**.
5. Re-test on the shore, props off: [docs.md](docs.md) §7.

`guardian.py` needs no install: MCS runs it from this folder. A `git pull` updates it.

### Every session

Nothing to do. Before the boat leaves, check that the GUARDIAN box says **ON** and that the
SIGNAL STRENGTH box says *Auto-return armed*. At the end, *Turn Off Connection* asks whether to
switch the guardian OFF (the usual choice) or keep it ON.
