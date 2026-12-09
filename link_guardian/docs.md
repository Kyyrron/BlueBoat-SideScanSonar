# Link Guardian — full documentation

*The short version (every safety measure, install and update) is [README.md](README.md). This file
holds the detail: every behaviour, setting, test and fix.*

All our software runs on the laptop and steers the boat over the Base Station WiFi. If that link
drops, nothing steers the boat any more and it keeps its last thrust. The **Link Guardian** is a
Lua script on the boat's autopilot (ArduPilot Rover): when the laptop goes silent it stops the
thrusters, then drives the boat back along the path it came (or along a **safety way back** drawn
for the run, §2), until you press **Take back control** in MCS once the link is back (since
2026-12-02; before, it handed back by itself at the first laptop heartbeat).

Since 2026-12-02 MCS also watches the **WiFi signal** between the boat and the Base Station and
sends the boat home **before** the link breaks (the **weak-link return**, §2).

**ON by default in every real-robot session**, shown in the **GUARDIAN** box of MCS.
Tested on the real boat.

## 1. The parts

- `autopilot/link_guardian.lua`: the guardian, installed once on the autopilot (§3).
- `laptop/guardian.py`: its helper on the laptop. MCS starts `guardian.py watch` with every
  real-robot session; it switches the guardian ON, reports the **Guardian Home** (§2) and feeds
  the GUARDIAN box. Its other commands (`check`, `setup`, `on`, `off`, `reclaim`, `set_home`) are
  what the box's buttons call; `safety_load` / `safety_clear` are sent by MCS at START RUN / STOP RUN,
  `rth_start` / `rth_stop` by MCS's weak-link return, `rth_estop` at every E-STOP (2026-12-03), `guardian_params` by the SIGNAL STRENGTH
  box's **?** window (**Apply guardian settings**: the neutral and takeover delays).
- `laptop/link_radio.py` (2026-12-02): reads the boat's WiFi signal from the Base Station's router
  (from the owner's `link_monitor.py`); `guardian.py watch` uses it and reports the reading to MCS.
  Also a stand-alone tool: `python3 link_guardian/laptop/link_radio.py --password <router password>`
  prints *Signal strength: -68 dBm (64 %)  FAIR* once a second.
- `test/`: offline checks (no boat): `lua_harness.py` runs the real script against a simulated
  autopilot, `test_guardian_safety.py` checks `guardian.py`'s upload logic, the weak-link return
  orders and `link_radio.py` against a fake router (§7).

The script decides that the laptop is gone by watching the heartbeat MAVROS sends once a second
(MAVLink system 1, component 191).

## 2. What happens, and when

**At session start** the guardian switches ON by itself and the autopilot is armed (so it can
drive the boat later). From then on the script records the boat's **trail**: one point every
2 m. Its first point is the **Guardian Home** (below).

**When the link drops**, counting from the last laptop heartbeat:

| After | The boat |
|---|---|
| 0 – 7 s | Nothing changes: the thrusters keep the laptop's last command. |
| **7 s** | **Thrusters to neutral**: zero thrust, the boat drifts to a stop (see below). 3 s until 2026-12-02: short WiFi gaps no longer stop the boat. |
| **15 s** | **Takeover**: the autopilot takes the thrusters, arms itself if the session could not arm it (**never after an E-STOP**: below), and drives back along the trail, newest point first — or along the run's **safety way back** if it has one (below). |
| at the Guardian Home (or the way back's last point) | **Holds position there** (LOITER) and waits. |

If the trail is empty, the boat goes straight to HOME instead (RTL; HOME is kept on the Guardian
Home, so it is the same point).

**When the link comes back:**

- before 15 s: the laptop simply drives again (the thrusters are released at the first heartbeat);
- after the takeover (since 2026-12-02): **the guardian keeps driving home.** MCS orders nothing
  during the loss; as soon as it hears the boat again it closes its motor gate (since 2026-12-03:
  in GUIDED / RTL the laptop's RC throttle would raise the autopilot's speed; Take back control
  re-opens it). Once the link is fine again (heartbeat back, signal not WEAK, for 5 s)
  it warns you (green banner, a rising sound, **Take back control** highlighted in the SIGNAL
  STRENGTH box). **One press** of **Take back control** (that box or the GUARDIAN box) gives the
  boat back: it holds where it is (HOLD, thrusters back to the laptop, MANUAL), the run stays
  paused, the motors come back on; **Continue Original Mission** to go on. **Turn OFF** does the
  same. Not pressed, the boat finishes the way home and LOITERs there.
- **(Owner, 2026-12-06: "if we are connected to the robot, we should at ANY time be able to
  move it manually")** The warning comes at the **first** heartbeat back (no 5 s wait), and
  **any command takes control back**: an arrow key, a Manual Target click or Continue Original
  Mission while the guardian drives sends the same hand-back (`LGRD_RTH = 3`) and MCS re-opens
  the motors once MANUAL, with no hold target over your command (the arrows / the clicked
  target drive the boat).
- **A new session while the guardian drives** (Turn Off Connection → Keep ON, then a relaunch;
  an MCS restart): `robot_interface` arms and goes to override at connection, so the script
  stands down (*laptop took the thrusters - watching*, MANUAL). Since 2026-12-06 MCS treats that
  as a hand-back: it holds the boat where it is (Manual Target), re-opens the motor gate it had
  closed and says *CONNECTED — the guardian handed the boat back*. Before, the boat drifted with
  the gate closed until E-STOP + Stop Override → Release → Override (field test 2026-12-04).

A second loss later drives back from where the first one stopped.

### Before the link drops: the weak-link return (2026-12-02)

`guardian.py watch` reads, once a second, how strongly the Base Station's WiFi router
(192.168.2.3) receives the boat, in dBm (the router's management interface, the same value as its
web page). MCS shows it in the **SIGNAL STRENGTH** box (top-left of the map) as a bar from 0 %
(red) to 100 % (green) and the words of the owner's test script:

| Signal | Level | MCS |
|---|---|---|
| ≥ −65 dBm | **GOOD** | green bar |
| −65 … −75 dBm | **FAIR** | amber bar |
| −75 … −82 dBm | **WEAK - risky** | red bar, **banner + sound**, red area on the map |
| < −82 dBm | **BAD - loss likely** | as WEAK, and the 5 s count below |
| the boat missing from the router | **NO BOAT on the WiFi** | as WEAK, **no** return (a full loss) |
| autopilot heartbeat silent > 3 s | (Heartbeat row *SILENT*) | as WEAK (warning, red area), **no** return |

The % only rescales dBm (−100 dBm = 0 %, −50 dBm or better = 100 %). These thresholds are a rule
of thumb, **not yet checked on our boat**; they are MCS settings (`"link": {...}` in
`~/.config/blueboat_mcs/config.json`).

- **Warning:** the first time the link gets WEAK (again after 30 s not weak): a big banner on
  the map and a sound. Click the banner to hide it. (2026-12-06, owner: "if the connection is
  stable, say so directly") WEAK alone is **amber**, *still connected and controllable*; it turns
  red (*LINK AT RISK*) only for BAD, the boat off the WiFi or a silent heartbeat. When the link is
  fine again the banner is replaced **at once** by a green *CONNECTED — link stable*, and the
  SIGNAL STRENGTH box's **Link** row says *CONNECTED — stable* / *weak signal, still
  controllable* / *signal BAD* / *NO HEARTBEAT*.
- **Red area:** every place the boat was while the link was WEAK or worse is painted translucent
  red on the map (darker where BAD). It cannot be switched off; **Clear Paths** clears it.
- **Weak-link return:** **5 s continuously BAD** (a measured signal, the boat still heard) while
  the guardian is ON and the boat armed → MCS holds the boat where it is (a Manual Target: a run
  is paused), stops the motors (`disable`: thrusters at neutral) and asks the script to take over
  **now** (`LGRD_RTH = 1`). The script answers *weak link - returning (laptop)* and drives home
  exactly as after a loss (safety way back or trail, LOITER at the end) — **while the link still
  carries the order**. Banner *WEAK-LINK RETURN*, a second sound.
- **Control back:** the boat keeps driving home until you take it back. Once the link is fine
  for 5 s (heartbeat here, signal not WEAK, or unreadable), MCS warns you (*LINK FINE AGAIN*, a
  rising sound, **Take back control** highlighted). One press: MCS moves the hold target to where
  the boat is and orders the hand-back (`LGRD_RTH = 3`); the script answers *control back -
  laptop order* (HOLD, thrusters back to the laptop, MANUAL); MCS re-opens the motors (`enable`).
  The boat **keeps station there, the run stays paused**: you decide (**Continue Original
  Mission**, STOP RUN, arrows).
- **A full loss is the guardian's alone:** with no heartbeat, or the boat off the router, MCS
  warns but orders nothing; the timers above apply (neutral 7 s, takeover 15 s), then the same
  offer once the link is fine. A return in progress simply continues.
- **The operator wins:** with an E-STOP latched, or the boat disarmed, there is no return (the
  banner only warns; the script refuses too: *return refused: boat disarmed*). An **E-STOP**
  during a return cancels it: the guardian gives the boat back, the boat stays stopped,
  **Motors back ON** (SIGNAL STRENGTH box) re-opens the motors at the boat's position.
  **Turn OFF** during a return is a Take back control. The return is armed again after 5 s of
  good link. See also *The E-STOP is never undone* below.
- **No data is not weak:** if the router cannot be read (wrong password, unreachable) the bar is
  grey with *NO DATA* and the **Router** row says why; only the heartbeat rule still counts.

### The E-STOP is never undone (owner, 2026-12-03)

A boat the operator disarmed while the laptop is connected is **never re-armed by the
guardian**, not even after a link loss.

- **How the script knows:** a disarm seen while the laptop was heard in the last 3 s, or MCS's
  order at every E-STOP (`rth_estop` → `LGRD_RTH = 4`). It says *disarmed by operator - E-STOP
  kept* (or *E-STOP kept*). If it was driving the boat home it gives the boat back at once
  (*E-STOP - control back*: HOLD, the laptop's mapping, MANUAL).
- **On a link loss** it then neither takes over nor arms: *link lost - E-STOP kept, not
  arming*, and it holds the thrusters at neutral for as long as the laptop is silent (on the
  laptop's mapping the thrusters ignore arming, so this matters).
- **Cleared** when someone else arms the boat: **Arm again** (after Release E-STOP), or a new
  session's arming (*armed by operator - E-STOP cleared*). An autopilot restart clears it too.
- A boat the session could **not** arm at connection (pre-arm failed: nobody disarmed it) is
  still armed by the guardian on a loss, as before.
- The GUARDIAN box says *ON — stopped by the operator: will NOT arm or return on link loss
  (Arm again re-arms)*.
- **Arm again** is greyed while the guardian (or a failsafe) holds the boat: it would put the
  thrusters back on the laptop's mapping under it. If that happens anyway, the guardian stands
  down (*laptop took the thrusters - watching*, MANUAL) so the neutral and takeover delays
  protect the boat again.

### When the laptop software fails (2026-12-03)

- **Thrust stream:** the script also listens to the laptop's RC override stream (MAVLink
  `RC_CHANNELS_OVERRIDE`, sent 20 times a second by `robot_interface`). If the laptop's
  heartbeat still arrives but no override has come for 2 s while the thrusters are on the
  laptop's mapping, `robot_interface` is dead or hung (MAVROS alive): **thrusters to
  neutral** (*no thrust stream - thrusters neutral*) until the stream comes back (*thrust
  stream back - released*). Without this, ArduPilot (no RC receiver) would hold the last
  thrust forever. A WiFi gap stops both heartbeat and stream and is left to the 7 s / 15 s
  delays.
- **Alive signal:** the script sends `NAMED_VALUE_FLOAT` *LGRD* once a second (1000 + its state
  + 10 when an E-STOP is kept + 100 while the stream rule holds neutral). `guardian.py` reads it
  from MAVROS's raw stream (`/uas1/mavlink_source`) and MCS shows it in the Setup row (*script
  alive*). Once seen, 5 s of silence turn the box red: **SCRIPT STOPPED — the boat is NOT
  protected**. ArduPilot's own failsafe (`FS_GCS_*`, RTL) is no backstop: on the laptop's
  passthrough mapping a mode change neither moves nor stops the thrusters.
- **Hand-back:** before giving the thrusters back to the laptop's mapping the script writes
  neutral on them, so a dead laptop's last thrust never comes back.

### Guardian Home and Set Home

The **Guardian Home** is where a drive back along the trail ends and the boat holds (LOITER):

- by default, **where the guardian came ON** (the session start);
- after **Set Home** (GUARDIAN box, guardian ON and connected; it asks for confirmation), **the
  boat's position at that moment**: the trail recorded so far is dropped and starts again from
  there. A link loss then brings the boat back along its path **to exactly this point**, then
  LOITER. Use it when the run has no safety way back (a loaded way back still wins during its
  run; the Guardian Home is used again after STOP RUN).

MCS draws it on the map as a green point **Guardian Home** (layer *Guardian Home*, ON by default)
and shows it in the box's **HOME** row (*guardian ON · lat, lon* or *Set Home · lat, lon*).

- **Only Set Home moves it** (since 2026-11-26; START RUN / STOP RUN no longer move HOME), and
  (2026-12-06) **the end of a safety way back the guardian drove**: the boat stays there, and
  later takeovers come back to it (HOME row *safety way back end*). The
  script keeps ArduPilot's own HOME on it (the RTL fallback goes to the same point).
- **"Exactly"**: the last point counts as reached within `WP_RADIUS` + 0.5 m (at most
  `LGRD_RADIUS`), so the boat drives up to it; LOITER then holds it within `LOIT_RADIUS`. Add the
  GPS error (≈ 1–2 m). Lower `WP_RADIUS` for a tighter stop.
- **How:** MCS sends `set_home`; `guardian.py` sets `LGRD_HOME = 1`; the script answers
  *home … set* with the coordinates and `LGRD_HOME = 0` (or *set home refused: …* and −1:
  guardian not ON, no GPS position).
- Lost with the trail when the autopilot restarts: the Guardian Home is then where the guardian
  comes ON again.

### Safety way back (GPS-anchored patterns)

A GPS-anchored pattern can carry a hand-drawn **safety way back**: in the Pattern Designer,
**✚ Safety way back** (key **B**), click its points in order; the **last point is where the boat
will hold**. It is saved with the pattern.

- **When it is used:** from **START RUN to STOP RUN** of a run on that pattern (the path, and the
  position keeping after its end). Outside a run, the trail as above.
- **What the boat does on a takeover:** it goes to the **point of the way back closest to it**
  (straight there), follows the way back **in the drawn order** to its last point, and LOITERs
  there. Take back control works as above; a second loss re-joins at the new closest point.
- **It stays at the end (owner, 2026-12-06).** Field test 2026-12-04: the boat followed the way
  back, did not stop at its end and went on to the Guardian Home. Cause: Rover refuses a GUIDED
  target outside GUIDED; when something switched the mode (ArduPilot's own GCS failsafe RTL, a
  connecting session's MANUAL) the next point's target was refused and the script fell back to
  an RTL — to HOME, the Guardian Home. Now: every target first puts the mode back to GUIDED;
  during a way-back takeover ArduPilot's HOME is the way back's **last point** (so any RTL, ours
  or ArduPilot's, ends there); and on arrival that point **becomes the Guardian Home**
  (*home … wayback*, MCS: *safety way back end*), so any later takeover — the trail after STOP
  RUN, a second loss, a new session — holds there too.
- **Turn Off Connection → Keep ON** (2026-12-06) stops the run but keeps its way back on the
  autopilot (no `safety_clear`), so the takeover that follows drives it. The next session's
  `guardian.py watch` clears a way back it did not load, once, when the guardian no longer
  drives (*a previous session's way back was still loaded (Keep ON): cleared*).
- **On the MCS map** it is drawn like in the designer (dashed orange line, its points, *LOITER*
  at its end) whenever its path is the mission shown: the next run's, the running one's, or a
  Gazebo launch's. Layer *Safety way back (guardian)*, ON by default.
- **How it gets to the boat:** at START RUN, MCS sends it to `guardian.py`, which uploads it as the
  autopilot's **mission** (we never use AUTO, so that storage is free), reads it back to check it,
  then sets `LGRD_SAFE = 1`. The script checks it and answers `LGRD_SAFE = 2` (*way back N pts
  ready*). At STOP RUN, `LGRD_SAFE = 0`.
- **If it cannot be loaded** (old script, upload refused, …) **the run starts anyway**: the GUARDIAN
  box's **Way back** row turns red and the state says *safety way back NOT loaded*, and a link
  loss uses the trail.

### What "neutral", HOLD and LOITER mean

- **Neutral (from 7 s)** = the script sends **1500 µs (zero thrust)** to both thrusters in place
  of the laptop's last command.
  - It is **not an emergency stop**: the autopilot stays armed, nothing latches, nothing has to be
    released. The laptop's next command simply takes over again.
  - It is **not position holding**: nothing steers, so the boat drifts with wind and current.
- **HOLD** (an ArduPilot mode, used for a moment while arming and handing back): the autopilot
  stops the thrusters. No position keeping either.
- **LOITER** (at the end of the drive back): **active position holding**. The autopilot drives the
  thrusters to keep the boat within `LOIT_RADIUS` of that point.

The guardian's neutral is also different from MCS's **E-STOP**: E-STOP stops the thrusters,
latches until you release it, and does **not** switch the guardian off. After an E-STOP and a
link loss the boat is **not** re-armed: it stays disarmed with its thrusters held at neutral
(owner, 2026-12-03; below).

## 3. Setup (once)

On the shore, props off or boat out of the water.

1. Start a real-robot session in MCS. The GUARDIAN box says *NOT INSTALLED* (expected).
2. Press **Apply settings**. It turns on Lua scripting (`SCR_ENABLE = 1`) and sets ArduPilot's own
   failsafe as a backstop that fires later than the guardian (`FS_GCS_ENABLE = 1`,
   `FS_ACTION = 1` RTL, `FS_GCS_TIMEOUT = 20`, `FS_THR_ENABLE = 0`), and the guardian's
   `LGRD_TIMEOUT = 15`, `LGRD_NEUTRAL = 7` once the script runs. Keep `ARMING_CHECK` non-zero.
3. Turn Off Connection, then restart the autopilot: BlueOS (`http://192.168.2.2`) →
   *Autopilot Firmware* → *Restart Autopilot*.
4. Upload the script: BlueOS → *File Browser* → put `autopilot/link_guardian.lua` in the
   `scripts` folder: `configs/ardupilot-manager/firmware/scripts/` (older BlueOS) or
   `ardupilot_logs/firmware/scripts/` (newer - to try first).
5. Restart the autopilot again.
6. Start a session, press **Apply settings** once more. The box must show
   **ON — retraces its path after 15 s without this laptop** and Setup **READY** (its tooltip:
   *Weak-link return: supported*).
7. **Router password** (weak-link return): the Base Station router's login is user `admin`,
   password `admin`. Put it in `~/.config/blueboat_mcs/config.json` on the laptop:
   `{"link": {"router_password": "admin"}}`, then restart the MCS session. It reaches
   `guardian.py` in its environment, never on a command line. The SIGNAL STRENGTH box then shows
   dBm; without the file it shows *NO DATA* and *router login refused*.

**To update the script:** upload the new file over the old one, restart the autopilot, press
**Apply settings**, then re-test (§7).

## 4. Every session

Nothing to do. Before the boat leaves, read the GUARDIAN box:

| Box says | Do |
|---|---|
| **ON — retraces its path after 15 s…** | Nothing, all good. The boat comes back to the **Guardian Home** on the map; press **Set Home** to move it to where the boat is now. |
| **ON — follows the safety way back after 15 s…** | Nothing: a run with a safety way back is in progress (row **Way back**: *N pts until STOP RUN*). |
| **ON — safety way back NOT loaded…** | The run goes on, but a link loss would use the trail. The **Way back** row says why. |
| **ON — autopilot disarmed: arms itself on link loss** | Press **Arm again** (also during a run since 2026-12-06: the boat holds where it is first) so a pre-arm problem shows now. *PreArm:* messages say why. |
| **ON — stopped by the operator: will NOT arm or return on link loss** | After an E-STOP: Release E-STOP, then **Arm again** when the boat may move again. |
| **SCRIPT STOPPED — the boat is NOT protected** | The script on the autopilot stopped sending its alive signal: bring the boat back, restart the autopilot, check the `Lua:` messages. |
| **OFF — the boat will NOT return** | Press **Turn ON**. |
| **NOT INSTALLED / NOT READY** | See §3 and the Setup row's tooltip. |
| **LINK LOST / TAKEN OVER** | The guardian drives home. Once the link is fine, MCS warns: press **Take back control** (one press). |
| **RETURNING — weak link…** | The weak-link return (§2): it drives home until **Take back control** (offered once the link is fine); E-STOP stops it. |

And the **SIGNAL STRENGTH** box (top-left of the map): **Auto-return** *armed — after 5 s BAD*
is the normal state; *off: …* says why the boat would not be brought back (guardian OFF, E-STOP,
boat disarmed, old script); **Router** must not say *login refused* / *unreachable*.

**Ending the session.** *Turn Off Connection* asks: **Guardian OFF + disarm** (usual: the boat
stays where it is), **Keep ON** (the boat comes back by itself after 15 s), or **Cancel**.

**Switching it off:** **Turn OFF** in the box, or `LGRD_ENABLE = 0` from QGroundControl.

## 5. Settings (`LGRD_*`, in QGroundControl)

| Parameter | Default | Meaning |
|---|---|---|
| `LGRD_NEUTRAL` | 7 s | Silence before neutral thrust (0 = off; keep below `LGRD_TIMEOUT`). 3 s until 2026-12-02: a value saved on the autopilot stays, so press **Apply settings** after updating the script. |
| `LGRD_TIMEOUT` | 15 s | Silence before the takeover. |

| `LGRD_TRAIL_D` | 2 m | Distance between trail points. |
| `LGRD_RADIUS` | 3 m | A trail point counts as reached (keep above `LGRD_TRAIL_D`). |
| `LGRD_PT_MAX` | 60 s | A point not reached in this time is skipped (longer for a long leg: 2 × its length / `WP_SPEED`). |
| `LGRD_SAFE` | 0 | Safety way back: 0 none, 1 asked by the laptop, 2 loaded and checked, −1 invalid. Reset at every boot. Set by `guardian.py`, not by hand. |
| `LGRD_SAFE_N` | 0 | Number of points of the uploaded way back. |
| `LGRD_HOME` | 0 | Set Home: 1 = set it here, 3 = report it (both from `guardian.py`); the script answers 0 (done) or −1 (refused). Reset at every boot. Not by hand. |
| `LGRD_RTH` | 0 | Weak-link return: 1 = take over now (from `guardian.py`, MCS's order); the script answers 2 (returning) or −1 (refused: guardian not ON, laptop not heard yet, boat disarmed). **3 = give control back** (Take back control, Turn OFF; since 2026-12-02 the only hand-back besides `LGRD_ON = 0`, also after a link-loss takeover); the script answers 0 (*control back - laptop order*, or *nothing to hand back*). **4 = E-STOP** (2026-12-03, MCS at every E-STOP): latched, handed back if in charge; answered 0 (*E-STOP - control back* / *E-STOP kept*). 3 and 4 are obeyed only while the laptop's heartbeat arrives. Reset at every boot. Not by hand: with the laptop dead, **`LGRD_ON = 0` in QGroundControl** gives the boat back. |
| `LGRD_ENABLE` | 1 | Master switch; 0 = off at once. |
| `LGRD_ON` | 0 | Set by MCS each session; reset at every autopilot boot. |
| `LGRD_SYSID` / `LGRD_COMPID` | 1 / 191 | Identity of the laptop's MAVROS heartbeat. |

These two are set from MCS (2026-12-02): SIGNAL STRENGTH box → **?** → **Settings (laptop)** →
*On the boat*: **Apply guardian settings** asks for confirmation, `guardian.py` writes them, reads
them back (and raises `FS_GCS_TIMEOUT` if ArduPilot's own failsafe would fire first) and the window
says what came back. Refused during a run or while the guardian drives. The values are kept in
MCS's `config.json` (`"guardian": {"neutral_s", "timeout_s"}`) and become what **Check** compares
with and **Apply settings** writes.

Drive-back speed is `WP_SPEED`, RTL speed `RTL_SPEED`: keep both slow in enclosed water.

## 6. Limits

- **The first 7 s keep the last thrust** (about 3.5 m at 0.5 m/s, or 7 s of a turn). The weak-link
  return only covers a link that **fades**; a sudden total loss (Base Station power, laptop WiFi
  card) still has these 7 s. With the guardian OFF, or the script stopped (*SCRIPT STOPPED*),
  nothing ever stops the boat.
- **Weak-link return:** needs the router readable (its password in MCS's config) and the current
  script; its dBm thresholds are not yet checked on our boat. Which station is the boat: the
  router's only one, else the one whose address is the boat's (`192.168.2.2`, `.92`, `.93`, `.94`),
  else `link.boat_mac`. If the laptop dies during a return, the boat finishes it and LOITERs; the
  next session's **Take back control** (or `LGRD_ON = 0` in QGroundControl: `LGRD_RTH = 3` needs
  the laptop's heartbeat) gives it back.
- **Control comes back only on Take back control** (or Turn OFF / E-STOP): a boat the guardian
  drives home keeps going even with a perfect link until someone presses it.
- **It goes back to the Guardian Home** (where the guardian came ON, or the last Set Home), not
  to the run start, and only over water the boat already crossed since then.
- **It needs a GPS fix and passing pre-arm checks** to arm. Otherwise it waits in HOLD (thrusters
  stopped, drifting) and keeps retrying. It never arms a boat the operator stopped (E-STOP).
- **The thrust-stream rule** needs the laptop's heartbeat: a laptop wholly gone is the 7 s / 15 s
  case.
- **The trail is lost if the autopilot restarts.** The safety way back is not: `guardian.py`
  loads it again by itself after the restart (if the laptop is connected).
- **Safety way back:** the boat goes **straight** to the closest point of the way back, so draw it
  where a straight approach from the survey area is safe. At most 200 points. It needs
  `guardian.py` running when the run starts (it always does in an MCS session).
- **Thrust range:** ArduPilot sets the thrusters' zero point only while disarmed. Armed too
  early, "zero thrust" comes out as full reverse (about 1100 µs). So arming always waits 3.5 s
  disarmed first. Keep `ARMING_CHECK` non-zero as a second guard.
- **Firmware:** Rover 4.5 or newer.

## 7. Re-test after any change

Props removed, QGroundControl's *MAVLink Inspector → `SERVO_OUTPUT_RAW`* open.

1. Start a short run, cut the Base Station power for 25 s. Expect *thrusters neutral* at 7 s
   (`servo1_raw` / `servo3_raw` = 1500), *taking over* at 15 s, then *retracing the path* and
   *holding*. **While holding, both must read 1500 ± 100 µs**; about 1100 is a failure.
2. Restore power: the boat **keeps driving home** (*laptop back - press Take back control*);
   5 s later MCS warns (*LINK FINE AGAIN*, a rising sound, **Take back control** highlighted).
   Press it once: *control back - laptop order*, MANUAL, the boat holds there, the run paused;
   **Continue Original Mission**; box back to ON.
3. Repeat after an E-STOP: *E-STOP kept*, then at 15 s *link lost - E-STOP kept, not arming*;
   the boat stays **disarmed**, both outputs at 1500. Restore power, Release E-STOP, **Arm
   again**: *armed by operator - E-STOP cleared*. (A weak-link return is refused while
   disarmed: *return refused: boat disarmed*.)
4. Cut for 12 s only: *thrusters neutral* at 7 s, then *thrusters released*, no takeover.
5. **Safety way back:** draw a short one on a GPS-anchored pattern, start a run; the **Way back**
   row must say *safety way back (N pts)*. Cut the power: at 15 s *safety way back from pt k/N*;
   the boat goes to the closest point, follows the way back and holds at its end (*end of way back
   - holding*). Restore power: Take back control as in step 2. After STOP RUN the row says *its own trail*.
6. **Set Home:** with no safety way back, drive a little, press **Set Home**: the HOME row says
   *Set Home · …* and the green *Guardian Home* point moves to the boat. Drive 20 m away, cut the
   power: the boat retraces to that point (*back at path start - holding*) and LOITERs on it.
7. **Weak-link return, at the dock** (props off; no need to drive out of range): start a
   session; in the SIGNAL STRENGTH box's **?** → **Settings (laptop)**, raise the thresholds
   above the dock's signal, e.g. GOOD −20, FAIR −30, WEAK −40 dBm, **Apply and save**; start a
   run. Expect the WEAK banner and sound, the red area under the boat, then 5 s
   later *WEAK-LINK RETURN* (second sound), the run paused, *weak link - returning (laptop)* and
   the servo outputs from the autopilot. It keeps driving home. Press **Take back control**
   (once): *control back - laptop order*, mode MANUAL, the motors back on, the boat keeps
   station. Afterwards **Defaults** → **Apply and save** in the same window.
8. **E-STOP during a return** (same setup): *CANCELLED*, the boat stays stopped and is not re-armed
   (the guardian gives the boat back: *control back - laptop order*); **Motors back ON** re-opens
   the motors. **Clear Paths** empties the red area; START RUN does not.
9. **Apply guardian settings:** **?** → *On the boat*, e.g. 8 s / 15 s → **Apply guardian
   settings** → confirm: *Written on the autopilot — written and read back…*; **Check** then
   compares with 8 s. Put back 7 s / 15 s the same way.
10. **On the water**, slowly away from the Base Station until BAD: the boat comes back by itself;
   once the link is fine for 5 s MCS warns; **Take back control**, the boat holds there, the run
   paused; **Continue Original Mission** resumes it. Note the dBm where the link really drops: it
   sets the thresholds.
11. **E-STOP during a takeover** (2026-12-03): cut the power 20 s (takeover), restore it, press
   E-STOP while the boat drives home: *E-STOP - control back*, MANUAL, disarmed. **Arm again**
   stays greyed until then. Cut the power again for 25 s: the boat is **not** re-armed.
12. **Thrust stream** (2026-12-03, props off, a session in override): kill only
   `robot_interface` (`pkill -f robot_interface`): within 2 s *no thrust stream - thrusters
   neutral*, both outputs 1500. Restart the session to recover.
13. **Alive signal** (2026-12-03): the Setup row says *script alive*. Set `SCR_ENABLE = 0` and
   restart the autopilot (or remove the script): the box turns red, *SCRIPT STOPPED*. Undo it.
14. **Way back end** (2026-12-06): a run with a way back that does **not** end at the Guardian
   Home; cut 25 s. The boat follows it and holds at its last point (*end of way back -
   holding*, then *home … wayback*: the green point moves there). Wait a minute: it stays.
15. **Keep ON** (2026-12-06): same run, **Turn Off Connection → Keep ON**: 15 s later the same.
16. **New session during a takeover** (2026-12-06): relaunch while it drives or holds: *laptop
   took the thrusters - watching*, then MCS's *CONNECTED — the guardian handed the boat back*;
   the boat holds there, motors on; arrows work at once.
17. **Any command** (2026-12-06): a takeover, link back, then an arrow key only: *control back -
   laptop order*, the arrows drive the boat.

**Offline, before going to the boat** (no hardware needed):

```bash
python3 -m venv /tmp/luavenv && /tmp/luavenv/bin/pip install lupa      # once
/tmp/luavenv/bin/python link_guardian/test/lua_harness.py              # ALL SCENARIOS PASSED
source ~/ros2_ws/install/setup.bash && python3 link_guardian/test/test_guardian_safety.py
```

On the laptop, connected to the boat, the router reading alone (the owner's test, no MCS needed):
`python3 link_guardian/laptop/link_radio.py --password admin`.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| *NOT INSTALLED* | `SCR_ENABLE` not 1, wrong folder (try the other one in §3), or no restart. |
| *SCRIPT STOPPED — the boat is NOT protected* | The script stopped sending its alive signal (a `Lua:` error, out of memory, scripting off). Bring the boat back by hand, restart the autopilot. |
| Setup: *no alive signal (older script?)* | Upload the current `link_guardian.lua` (§3, *To update the script*). If it is current, MAVROS does not publish `/uas1/mavlink_source`. |
| *no thrust stream - thrusters neutral* | The laptop is heard but `robot_interface` sends no thrust: restart the session. |
| **Arm again** greyed: *the guardian is in control* | Press **Take back control** first. |
| *link lost - E-STOP kept, not arming* | Normal after an E-STOP: the boat stays where it drifts. Bring the link back, Release E-STOP, **Arm again**. |
| *NOT INSTALLED* although the file is there | The script did not load: its error is a `Lua: Error: …` message at autopilot start (BlueOS / QGroundControl messages). Keep the script under ArduPilot's limit of 100 locals in the main chunk (`lua_harness.py` checks it). |
| Setup: *Laptop identity* fails | Copy the values from the tooltip into `LGRD_SYSID` / `LGRD_COMPID`. |
| *thrusters neutral* while the link is fine | Heartbeats arrive late: raise `LGRD_NEUTRAL`. |
| Takeover while the laptop is fine | WiFi drops over 15 s: move the Base Station. |
| Idle near 1100 µs after a takeover | Thrust range not set (§6). Report it with the dataflash log (`LGRD` records). |
| Box stays *TAKEN OVER* | Normal until you press **Take back control** (one press). If it stays after that, check Setup for *Script version*. |
| Boat stops at every trail point | `LGRD_RADIUS` too small against `LGRD_TRAIL_D`. |
| Way back: *script too old (no LGRD_SAFE)* | Upload the current `link_guardian.lua` (§3, *To update the script*). |
| Way back: *mission read back differs* / *upload refused* | Start the run again; if it repeats, check the WiFi link. The trail is used meanwhile. |
| *Safety way back* tool greyed in the designer | The pattern is not GPS-anchored: *Set GPS Origin…* first. |
| **Set Home** greyed: *no Set Home* | Upload the current `link_guardian.lua` (no `LGRD_HOME` on the autopilot). |
| *set home refused: no position* | No GPS fix yet on the autopilot. |
| SIGNAL STRENGTH: *NO DATA*, *router login refused* | Set `"link": {"router_password": "admin"}` in `~/.config/blueboat_mcs/config.json`, restart the session. |
| SIGNAL STRENGTH: *router unreachable* | The laptop does not reach 192.168.2.3 (Base Station cable / WiFi), or `link.router_host` is wrong. |
| Router row: *N stations on the Base Station WiFi* | Another device is on the Base Station WiFi: set the boat radio's MAC in `link.boat_mac`. |
| Auto-return *off: old script* | Upload the current `link_guardian.lua` (no `LGRD_RTH` on the autopilot). |
| *return refused: …* | The guardian was not ON, the script had not heard the laptop yet, or the boat was disarmed. The return is over and you get control back at once: the boat holds where it is (run paused), motors on; bring it back yourself. |
| *RETURNING* stays after the link is good | Normal: it drives home until you take control: **Take back control**, or any command (arrows, Manual Target, Continue Original Mission). |
| The boat went past the way back's end to the Guardian Home | Upload the current `link_guardian.lua` (2026-12-06): an older one fell back to an RTL to the Guardian Home when the mode was switched under it. |
| After a relaunch the boat drifts, arrows do nothing | Update MCS (2026-12-06): it now holds the boat and re-opens the motors when the guardian stands down. Meanwhile: **Motors back ON** in the SIGNAL STRENGTH box. |
| *Control not back after 15 s* | The hand-back order did not get through: press **Take back control** again; else `LGRD_ON = 0` in QGroundControl (gives the boat back even with the laptop dead). |
| Apply guardian settings: *NOT written: …* | The reason follows: a run is active (STOP RUN first), the guardian drives (take back control first), an old script (upload it), or no answer (link). |
| Returns at the dock with a good signal | The thresholds are too high (§7 step 7 left in place?): **?** → **Settings (laptop)** → **Defaults** → **Apply and save**. |
