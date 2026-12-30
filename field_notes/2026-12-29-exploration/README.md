# Field session 2026-12-29: camera geometry, distances, motion, perception pitfalls

Collected by driving the platform by hand (Claude via the rnk-rpi HTTP API)
in the living room / kitchen, to ground the agent's prompts in measured
facts. Every action is in `log.jsonl` (camera pose, controller result line
for each move/rotate, notes). Frames are in `frames/` (640x480, the agent's
`scaled=true` snapshots); `frames/pre/` holds the earlier chair-count
session. `rnk_field_helper.py` is the script used (aim, wait, snapshot,
move, log).

Firmware/software state: rnk-rpi at the closed-loop controller with
arrival governor (commit 6c720f8), rotations capped at speed 0.6.

**Conventions.** Pan/tilt values below are the **raw rnk-rpi values**
unless marked "agent". The agent's `platform_client` flips pan:
`agent pan = -rpi pan` (agent: positive = look right). Tilt is not flipped.

---

## 1. Camera geometry

| Quantity | Measured | How |
|---|---|---|
| Horizontal FOV | **~85-90°** (~7.3 px/deg on 640 px) | robot rotated +20°, door edge moved ~145 px (frames 006 -> 007) |
| Pan scale | **0.1 pan ≈ 16-19°**, so ±1.0 ≈ ±170-180° | pan ±0.1 from a reference (frames 008-010) |
| Pan direction | rpi +pan = look **left**; agent +pan = look **right** | same frames |
| Pan range | both ends look backward over the robot; no early stop | frames 053-056 |
| Tilt scale | **1.0 tilt ≈ 56°** (~410-420 px per tilt unit) | tilt series 001-005 |
| Level (horizon at image center) | **tilt ≈ -0.5** | far floor/wall line near image center at tilt -0.45 (011) |
| tilt 0 | looks **~25-30° up**: mostly ceiling, people's torsos | 004, 005 |
| Lowest tilt | ≈ -0.85..-0.9 (asking -1.0 gives little more than -0.85) | 001 vs 002 |
| Robot's straight-ahead in the image (pan 0) | **x ≈ 250, not 320** (camera ~9-10° right of the chassis axis, or the arrow mark is off-center) | arrow on the platform edge, frames 036-050. **Resolved 2026-12-30:** the arrow is centred and points straight; the camera mount is turned ~9.6° right. The rnk-rpi now corrects pan (`CAMERA_PAN_ZERO` = 0.053), so these frames predate the correction |

What the current prompt gets wrong:
- "Camera has really small FOV. Objects appear much closer than they really
  are": the FOV is fairly wide (~85-90°), comparable to a phone's main camera.
  What makes distances deceptive is the **very low camera height**: far
  floor-contact points crowd near the horizon, so floor-based distance cues
  only work within about 1 m (see 2).
- "tilt: 0 = center": tilt 0 is not level, it looks well above the horizon.
  Level is about -0.5; looking at the floor in front of the robot needs
  -0.6..-0.85.

## 2. Distance from the image (floor-contact row)

The platform's own front edge is visible at the bottom of the frame at max
down tilt (a dark arc at y ≈ 440-455, with an arrow mark at x ≈ 250). The
row where an object's base meets the floor gives its distance. Measured on
the green bin, backing away from contact in encoder-measured steps
(frames 036-051):

| Distance from the platform's front | base row at tilt ≈ -0.85 (max down) | base row at tilt -0.6 |
|---|---|---|
| 0 (touching) | hidden under/at the platform edge | - |
| 10 cm | ~440 (just above the edge) | - |
| 20 cm | ~360 | - |
| 30 cm | ~295 | - |
| 50 cm | ~222 | ~340 |
| 75 cm | ~188 | - |
| 100 cm | ~170 | ~278 |
| ~2-4 m | - | ~225-240 (barely changes) |

Rules of thumb for the prompt:
- At max-down tilt, **the lower half of the image is the first ~25 cm in front
  of the robot**; an object whose base touches the platform edge is in contact.
- Beyond ~1 m the base row hardly moves (2-4 m all sit near row 225-240 at
  tilt -0.6). Use apparent **size** change between steps instead: the bin's
  width grew 75 -> 87 -> 112 px over two 50 cm steps.
- An object's base above the image center at tilt -0.6 is far (> ~1.5 m).

## 3. Motion accuracy (floor, speed 0.25-0.4)

- **Rotations**: 18-180° land within ~1-3° (encoder overshoot 0-6 ticks;
  2.07 ticks/deg). Rotating +20 then -20 returned the image to within ~2°.
- **Moves drift**: forward, the **left** wheel coasts past the target more
  (+7..+22 ticks vs +0..+5 right), so the robot curves **right ~2-4° per move**.
  Backward it's mirrored (the right wheel coasts +15..+29), so it curves the
  other way. Three forward 50 cm moves moved the bin from x=373 to x=150 in
  the frame.
  - Prompt: after each `move` >= 30 cm, expect a few degrees of heading
    error. Re-aim at the target from the new frame, don't assume the heading
    held.
  - Platform: per-direction coast compensation (stop the coasting wheel a
    few ticks early) would remove most of this.
- Move distance overshoot: +0..+22 ticks (0-3 cm). Fine for navigation.
- Speed: 50 cm at speed 0.3 takes ~2.2 s; 10 cm ~0.8-1 s.

## 4. Contact / obstacle behavior: not detected

Driving into the bin at 0.25 (step 13, `log.jsonl`) produced **no stall
error**. The blocked right wheel got repeated standstill kicks (0.50) and
one boost (0.90), each gaining a few ticks (pushing the light bin /
slipping), so it never went 1 s without ticks. The move reported success
after 3.3 s (normally ~0.9 s) and the robot yawed left; the bin was nudged.

Implications:
- The agent **cannot rely on a motor error to tell it about an obstacle**. A
  light object will simply be pushed. The only signals are the image and
  the move taking much longer than usual.
- Platform follow-ups (not implemented): report a `contact_suspected`
  warning in the move result when a wheel needed kicks after it had already
  been moving, or when the move took > 2x its planned time; consider
  kicking only at the start of a move.

## 5. Camera "moving" flag is unreliable

`GET /rnk/camera/status` often reports `moving: false` while a large pan is
still in progress: frames 052, 055 and 057 were taken mid-pan (reported pan
-0.45 / -0.55 / 0.56 for targets -0.66 / 0.8 / 0.0) even after waiting
for `moving: false` + 1.5 s, and frame 056 is motion-blurred. The tilt
status for the first -1.0 request was also stale (001).

- This is the likely cause of the prompt's "blurry image" remark.
- Agent code: `wait_until_camera_idle()` should wait until the reported
  pan/tilt are within ~0.02 of the commanded target (then ~1 s), not just
  for `moving: false`. Large pans (> 0.5) take several seconds.

## 6. Perception pitfalls seen

- **Occlusion makes counting unreliable from one spot.** Task "count the
  green chairs": the panorama from the start position said 5 (dining table).
  Driving past a shopping bag revealed a 6th at the kitchen counter. The view
  from the kitchen side showed 6 around the table, not 5, so 7 in total.
  Each new viewpoint changed the answer. For counting/inventory tasks the
  prompt should ask for at least two viewpoints on opposite sides, and to
  record per-location counts in the notebook rather than one number.
- **Color under backlight**: the sage/teal chairs read as light blue against
  the windows (frames pre/pan_-1.0, 054). Expect color shifts toward blue
  and lost detail near windows.
- **Own body in view**: when the camera looks backward (|pan| ≥ ~0.66), the
  robot's own body (Pi case with LEDs, wiring, a wheel) fills the bottom
  third of the frame (053-056). It's not an obstacle.
- **People are close and at torso height** at tilt ≥ 0: an adult next to
  the robot fills the frame (005). Children were around the table during
  the session.
- Near the table the view is a forest of chair legs (058): legs of
  different chairs are easy to merge or double-count.

## 7. Suggested prompt text (replacing "Remarks" and the ptz_absolute description)

```
## Camera facts (measured)
- Field of view is about 90° wide. The camera sits only a few cm above the
  floor, so far objects crowd near the horizon - judge far distances by how
  an object's size changes between steps, not by its height in the image.
- pan: 0.1 ≈ 18°; ±1.0 ≈ ±180° (looking backward over your own body).
  Positive = right.
- tilt: 0 looks well ABOVE the horizon (ceiling, people's torsos). Level is
  about -0.5. To see the floor in front of you use -0.6; to see your own
  front edge use -0.85 (the lowest).
- At tilt -0.85 your platform's front edge is the dark arc at the bottom of
  the image, with an arrow at x ≈ 250 marking straight ahead. Where an
  object's base meets the floor tells its distance from your front edge:
  near the edge = touching, lower half of the image = within ~25 cm,
  image center ≈ 50 cm, upper third ≈ 1 m.
- Looking backward (|pan| > 0.6) the bottom third of the image is your own
  body (electronics box, wires, a wheel) - not an obstacle.

## Motion facts (measured)
- Rotations are accurate to a few degrees. Straight moves drift a few
  degrees per move (to the right going forward): re-aim from the new frame
  after every move of 30 cm or more.
- You will NOT get a motor error when you bump into light objects - you push
  them. Before moving forward, check the floor ahead at tilt -0.6..-0.85.
  If an object's base is within ~25 cm of your edge, don't drive forward.
- When counting or searching, look from at least two positions: things
  behind nearby objects are invisible from one spot.
```

## 8. Applied (2026-12-29, same day)

- Prompt: section 7's text was adapted into `prompts/sections/body.txt`
  (`%%BODY%%`, shared by both system prompts), extended with "Telling
  whether you moved" - a local Qwen 27B repeatedly concluded the robot had
  not moved, because the image changes little (section 1/2) and the move
  result it saw was the platform's "queued" acknowledgement. Evidence per
  statement: `prompts/README.md`.
- Agent: `move`/`rotate` results now read `{"status": "completed",
  "moved_cm"/"rotated_deg": ...}` after the platform finished (errors
  raise as before).
- Agent: `wait_until_camera_idle()` waits for the reported pan/tilt to
  reach the target (or stop changing), not for the unreliable `moving`
  flag (section 5). Measured: a 0.7 pan now waits ~4.5 s and returns at
  the target.

## 9. Key frames

| Frames | Content |
|---|---|
| pre/snap1, pre/pan_* | start position, 7-position panorama |
| pre/table_*, 054, 058 | dining-table chair count from both sides |
| 001-005 | tilt series -1.0..0.5 at pan 0 |
| 006-010 | FOV / pan calibration (robot ±20°, pan ±0.1) |
| 011-013 | far-object distance attempt (fruit rack, ~4 m) |
| 014-035 | approach to the green bin, tilt -0.6 and -0.85 |
| 036-037 | contact with the bin (platform edge + arrow at the bottom) |
| 038-051 | backing away 5-100 cm (distance table) |
| 052-056 | pan range ends; own body in view; mid-pan captures |
| 057-060 | back at the dining table, under-table views |
