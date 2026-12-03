# Project history (superproject)

*Dated decisions and session outcomes, newest last, one short paragraph each, with the evidence to read. Module
histories: each module's own documents (`BlueBoat-SSS-Sim/docs/HISTORY.md`, `SSS-Dataset-Aug-Studio/docs/HISTORY.md`,
Control and MCS: skill `git-history`). Created 2026-11-18 (session 11) from the dated lines of the root
`CLAUDE.md` and the session handoffs.*

## 2026-08 to 2026-10: building the chain

- **2026-09-04.** `robot_interface` and `param_set` restore the default servo mapping themselves; CM-16 was
  reworded: a closed gate streams neutral instead of writing nothing (`docs/DESIGN.md` §5 CM-15, CM-16).
- **2026-09-14.** `BlueBoat-Control` and `BlueBoat-MCS` tagged `v1.0` (Control `65b15bb`, MCS `790934f`); frozen
  on 2026-09-18 (`docs/DESIGN.md` §3).
- **2026-09-17/18.** The simulator review (`sim_review.md`) and the project review (`project_review.md`); the
  review's Part 6 update plan was implemented on 2026-09-18 (`sim_review.md` Part 7).
- **2026-09-28.** Owner: all code runs on the laptop, nothing of ours on the boat (`.claude/CLAUDE.md` §1.1).
  Acquisition defaults equal in simulation and real water.
- **2026-09-28 to 2026-10-16.** Dated owner orders opened Control and MCS by additions (documentation splits,
  sea-state UI, run sessions, v1.1 run bags and replay, link guardian, live path update, the Perception companion
  in MCS): skill `git-history`.
- **2026-10-09.** Run-session plumbing exists only in a real-robot launch (CM-2 exception).
- **2026-10-14.** The connection-loss guardian (`link_guardian/`), the one owner-ordered exception to "nothing
  runs on the boat"; `LGRD_TIMEOUT` 5 → 15 s and the automatic hand-back on 2026-10-28.
- **2026-10-15.** Live path update `/blueboat/update_path` (`UpdatePath.srv`) added to Control.
- **2026-10-16.** BlueBoat-Perception became the station's one detection source; dataset mode.
- **2026-10-20.** Owner decisions: the module chain sonar → Perception → Belief → Replanner → Control; the
  headline detector is trained on simulated datasets (CM-11, which replaced "real imagery only"); Control and MCS
  are updated by additions only; new modules may own their interfaces package (CM-1).
- **2026-10-23.** Perception's YOLO over tiles (YOLO11s / YOLO26s, no trained weights yet).
- **2026-10-27.** SonarView's acquisition timing adopted (50 ms); a run bag can drive the simulated sonar.

## 2026-11: Belief, Replanner, and the simulator acceptance round

- **2026-11-02.** The GCS starts the simulated sonar beside a bag replay.
- **2026-11-04.** BlueBoat-Belief built (the Belief brief governs Belief's design).
- **2026-11-12.** Belief run under ROS (isolated graph, live in Gazebo, one real recording); Perception's image
  records feed Belief.
- **2026-11-13.** BlueBoat-Replanner built and installed (gate 278/0/0; dev loop on Belief's core, preliminary).
- **2026-11-13 to 2026-11-18. The simulator completion and acceptance round**, sessions 01–10 (evidence root
  `~/ros2_ws/sim_runs/sim_acceptance/`; criteria pre-registered in
  `00_README_order_rules_acceptance_criteria_FROZEN.md`): 01 sonar physics, 02 World Builder and campaign
  generator (object set version 2), 02b ray-cast fix, 03 sea state, 04 / 04b / 04c control plant, 06 the lever arm
  in the processor, GCS, Belief and Perception (2026-11-15), 09a / 09b run records and MCS options, 05 the
  acceptance report (literal verdict NOT READY), 10 the evidence report. One paragraph per session:
  `BlueBoat-SSS-Sim/docs/HISTORY.md`.
- **2026-11-15.** One set of transducer offsets across the chain (fore/aft arm −0.345 m, adopted from the
  simulator): the processor, the GCS (CR-SSS-1/2), Belief (CR-BEL-1, D-12) and Perception (CR-PER-1/2,
  `0d55d76`).
- **2026-11-18. The owner froze the simulator** (`sim-freeze-v1.0-2026-11-18`, code digest `cc29e08780aac4cd`)
  as a model-conditional tool; conditions in `SIM_VALIDITY_CONDITIONS.md`; decision
  `~/ros2_ws/sim_runs/sim_acceptance/freeze_decision.md`.
- **2026-11-18, session 11.** Post-freeze clean-up. 12.18 GB of regenerable acceptance data was deleted (every
  result kept); session 10's register entries were merged; every `CLAUDE.md` was brought under 200 lines, the
  moved text kept verbatim in topic files and `docs/DESIGN.md`; documents were merged (`docs/DOC_MAP.md`); the
  instruction files were audited. Report: `~/ros2_ws/sim_runs/sim_acceptance/11_cleanup/REPORT.md`.
- **2026-11-18, session 12** (Perception, in parallel). Confirmed that CR-PER-2 was already in the code; added
  tests (222 pass / 28 skip) and measured the A1 gap on real data (0.763 → 0.073 m):
  `~/ros2_ws/sim_runs/perception/handoff_12_cr_per_2.md`.
- **2026-11-18, session 13.** R-3 by owner order before the freeze tag: `full_mission_launch.py` takes `path_source`
  (outside the code digest, default unchanged); the Replanner's node clock `time_source` (`ros` in Gazebo, `wall`
  byte-identical by default); the whole chain ran once in Gazebo (a C2 development run, Replanner `done`, CR-PER-2
  confirmed live); `sim_acceptance/` reviewed again, nothing removed: `~/ros2_ws/sim_runs/replanner/handoff_13_R-3.md`.
- **2026-11-25.** The link guardian (`link_guardian/`) has been tested on the real boat (owner); the
  "not yet tested on the boat" status lines were updated (`link_guardian/README.md`, `docs/PROJECT_STATE.md`).
- **2026-11-25.** Owner order: the **safety way back**. A GPS-anchored designer pattern can carry a hand-drawn
  route; during a run of it a link-guardian takeover follows that route (from the point closest to the boat to its
  end, LOITER) instead of the trail. MCS additions (designer, run session, GUARDIAN box, map), `guardian.py`
  (mission upload) and `link_guardian.lua` (`LGRD_SAFE`, route logic); offline tests `link_guardian/test/`. Not yet
  tried on the boat (`link_guardian/docs.md` §7 step 5).
- **2026-11-26.** Owner order: the **Guardian Home**. The point a link-loss retrace ends at (the trail's first
  point) is drawn on the MCS map (*Guardian Home*); **Set Home** in the GUARDIAN box moves it to the boat's position
  (the trail restarts there; `LGRD_HOME`); only Set Home moves it (no more HOME move at run start / end). A path's
  safety way back is drawn whenever the path is shown, on its own map layer (ON by default). Offline tests pass
  (`link_guardian/test/`, MCS smoke); not yet tried on the boat (`link_guardian/docs.md` §7 step 6).
- **2026-12-01.** First upload of that script to the boat: ArduPilot refused it (*too many local variables (limit
  is 100) in main function*; standard Lua, and so the offline harness, allows 200), so no `LGRD_*` parameter
  existed and MCS said *NOT INSTALLED*. Constants and the Guardian Home state moved into tables (89 locals); the
  harness now checks the limit. `guardian.py` also had two older bugs found the same day: its
  `/mavros/statustext/recv` subscription was RELIABLE against MAVROS's best-effort publisher (it received no boat
  message, so Set Home and the safety way back could never be confirmed), and a command answer logged at a
  different severity from the same line crashed its worker thread (rclpy `ValueError`).
- **2026-12-02.** Owner order: the **weak-link monitor and return**. The guardian companion reads the boat's WiFi
  signal from the Base Station router (`link_guardian/laptop/link_radio.py`, from the owner's `link_monitor.py`);
  MCS shows it (SIGNAL STRENGTH box: bar, *-68 dBm · 64 % · FAIR*), warns at WEAK (banner + sound), paints where
  the link was weak on the map (cleared by Clear Paths), and after 5 s BAD with the guardian ON holds the boat,
  stops the motors and has the guardian drive it home while the link still carries the order (`LGRD_RTH`); 5 s
  FAIR or better hands back, the boat holding, the run paused. The guardian's neutral delay goes from 3 s to 7 s.
  BlueBoat-Control unchanged. Offline tests pass (Lua harness, `test_guardian_safety.py`, MCS `link ok`); the
  dBm thresholds are the POC's rule of thumb; not yet tried on the boat (`link_guardian/docs.md` §7 steps 7–9).
  Same day: neutral 7 s; a refused return gives control back at once; the SIGNAL STRENGTH box's **?** window
  sums up every behaviour of the boat and edits the laptop-side thresholds and timers.
  Same day, third order: **control comes back only on Take back control** (one press, the boat holds where it
  is, the run paused), never at the first heartbeat, also after a link-loss takeover; MCS warns once the link is
  fine for 5 s. A full loss (no heartbeat, the boat off the WiFi) is the guardian's alone: MCS orders nothing.
  No weak-link return while the boat is disarmed (the script refuses too). Turn OFF gives the boat back like
  Take back control. The **?** window's **Apply guardian settings** writes the boat's neutral / takeover delays
  (with confirmation and the autopilot's answer); the laptop keeps them as the reference of Check / Apply settings.
- **2026-12-03.** The 2026-12-01 fixes were made on a second computer while the 2026-12-02 orders were made on
  another, and the 2026-12-02 script had 125 main-chunk locals again (ArduPilot would refuse it). Merged: the
  2026-12-02 script with its constants, Guardian Home state, weak-link texts and return state in tables (94
  locals, same behaviour: every other line identical); `guardian.py`'s statustext subscription BEST_EFFORT (the
  weak-link return waits for the script's lines on it) and its two same-line severity switches split. Lua harness
  updated to the 2026-12-02 hand-back (Take back control) plus a weak-link return scenario: all scenarios pass.
- **2026-12-03.** Safety review of the link guardian (script, `guardian.py`, MCS), checked against the ArduPilot
  Rover 4.5 source: with no RC receiver the last override is held forever (`RC_Channel::update`), and on
  passthrough the thrusters ignore mode and arming (`SRV_Channel::output_ch`), so ArduPilot's GCS failsafe is no
  backstop. Reproduced in the Lua harness and fixed (owner orders: "if E-STOP, never re-armed by the guardian
  should win"; MCS may be changed): an E-STOP during a link-loss takeover followed by Arm again left the script
  "in charge" with the laptop on passthrough, so the next loss had no neutral and no takeover (the script now
  stands down; MCS greys Arm again under the guardian and sends `rth_estop`, `LGRD_RTH = 4`, at every E-STOP);
  an E-STOP was re-armed on a link loss (now latched); a dead `robot_interface` with MAVROS alive kept the last
  thrust (thrust-stream watch); a stopped script went unnoticed (alive signal, MCS *SCRIPT STOPPED*); the
  hand-back wrote no neutral first. Docs: `LGRD_ON = 0`, not `LGRD_RTH = 3`, gives the boat back from
  QGroundControl when the laptop is dead. Offline only (`docs/OPEN_ITEMS.md` SR-1).
