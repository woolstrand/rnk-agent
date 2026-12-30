# Prompts

| File | Role |
|---|---|
| `system_prompt.txt` | Main system prompt (autonomous agent persona). Used by default (`loop.system_prompt_path`). |
| `system_prompt_tomo.txt` | Persona variant; same tools/body sections. |
| `sections/body.txt` | `%%BODY%%` - measured facts about the robot's body, camera and motion. Static, shared by both prompts. |
| `sections/camera.txt` | `%%CAMERA%%` - current pan/tilt, filled in every step. |
| `sections/pose.txt` | `%%POSE%%` - wheel-odometry position since the agent started (from the platform's `GET /rnk/schedule` `pose`; omitted on older platforms). |
| `sections/time.txt` | `%%TIME%%` - current / previous step time. |
| `sections/todo.txt` | `%%TODO%%` - agent's todo list (omitted when empty). |
| `sections/observations.txt` | `%%OBSERVATIONS%%` - agent's notebook (omitted when empty). |

Section paths are configurable in `config.yaml` under `loop:` (see
`config.example.yaml`).

## Where the numbers in `sections/body.txt` come from

All measured in the 2026-12-29 field session, see
[`../field_notes/2026-12-29-exploration/README.md`](../field_notes/2026-12-29-exploration/README.md)
(frame numbers refer to its `frames/`). Re-measure if the camera, its
mount or the chassis change.

| Prompt statement | Evidence |
|---|---|
| ~90° field of view; driving changes the picture little; distant objects grow ~10-20% per 30-50 cm | robot rotated 20° -> scene shifted ~145 px of 640 (frames 006-007); bin width 75 -> 87 -> 112 px over 50 cm steps at ~2-3 m (014-024) |
| "completed" = wheels turned the full amount | platform encoders; `move`/`rotate` results are now reported as `completed` by `agent_loop.execute_action` (they used to be the platform's "queued" acknowledgement, which led a local Qwen 27B to conclude the robot never moved) |
| every 10° of rotation shifts the picture by one tick of the scale | ~7.3 px/deg on 640 px |
| pan 0.1 ≈ 18°, ±1 = behind you, own body visible at \|pan\| > 0.6 | frames 008-010, 053-056 (agent pan convention: positive = right; the raw rnk-rpi pan is the opposite sign) |
| tilt -0.5 = level, 0 ≈ 30° up, -0.85 = lowest with own front edge visible | tilt series 001-005, horizon at tilt -0.45 (011), platform edge 036-050 |
| front edge + arrow mark straight ahead | arrow at x ≈ 250 of 640 at pan 0 (036-050): the camera mount is turned 9.6°, now corrected by the rnk-rpi |
| distances from the yellow floor lines; size change beyond 2 m | backing away from the bin 5-100 cm with encoder-measured steps (038-051), see "Frame annotation"; without the overlay, bands per standard view |
| rotations accurate to a few degrees; moves drift a few degrees (now reported per move) | controller logs in `log.jsonl` (rotate 18-180° within 1-3°; left wheel coasts +7..+22 ticks forward); rnk-rpi now compensates the coast and reports the heading change |
| contact warning in move results | bumping the bin raised no error (step 13 in `log.jsonl`); rnk-rpi now reports a suspected contact |
| look from two positions when counting | chair count went 5 -> 6 -> 7 as the viewpoint changed |
| blurred picture after a large camera move | mid-pan frames 052, 055-057; the agent now also waits for the reported position to reach the target (`PlatformClient.wait_until_camera_idle`) |

## Frame annotation (distance overlay, drawn by the rnk-rpi)

Since 2026-12-29 (second change set) frames carry a distance overlay and
the prompt explains the marks instead of giving numeric rules of thumb.
Since 2026-12-30 the overlay is computed and drawn by the rnk-rpi (`app/camera/overlay.py`,
`GET /rnk/camera/snapshot?overlay=true`), so the agent, the web control
panel and test runs see identical marks from one camera model.

The overlay can be switched off: `vision.annotate_frames` sets the start
state, the dashboard's Overlay button switches it while running. The body
section follows it: text in `[[overlay]]...[[/overlay]]` is kept only with
the overlay on, `[[no-overlay]]...[[/no-overlay]]` only with it off (plain
landmark rules computed from the same camera model, e.g. "halfway up the
look_floor picture is 50 cm"). If the Pi can't draw the overlay for a step,
that step's prompt automatically uses the no-overlay text.

| Mark | Replaces | Basis |
|---|---|---|
| rotate scale along the top (ticks every 10°, labels every 30°) | "rotate ≈ 90 x (x_fraction - 0.4)" | equidistant lens, 418 px/rad (~7.3 px/deg), body axis at the image centre (x = 320; the rnk-rpi corrects the camera mount's 9.6° turn) |
| cyan straight-ahead line | "the arrow is ~40% from the left" | same |
| yellow floor lines 25/50/100/200 cm | the distance bands at tilt -0.85 / -0.6 | camera model fitted to the bin measurements: height 18.8 cm, 7.5 cm behind the front edge, level at tilt -0.507, rms error 6 px over 9 points (`tools/fit_camera_model.py`) |
| caption (camera direction in words) | - | pan/tilt scales |

The plain frame can be kept next to the overlaid one in the log
(`*_raw.jpg`, `vision.keep_raw_frames`, off by default: it costs a second
snapshot per step) for re-measuring.

Camera mount (resolved 2026-12-30): the arrow on the platform edge is
exactly centred and points strictly forward; the camera mount is turned
~9.6° to the right (the arrow appeared at x ≈ 250 of 640 at the camera's own
pan 0). The rnk-rpi corrects this (`PAN_ZERO` / `CAMERA_PAN_ZERO`), so pan 0
from the API is body-forward and the overlay's straight-ahead line is the
image centre.

## Motion results, pose and new actions

- `move`/`rotate` results carry the platform's motion report:
  `measured` (distance or angle from the wheel sensors), `drift` (heading
  change of a straight move, when ≥ 1.5°) and `warning` (suspected contact:
  a wheel stopped while driven, or the move took over twice its planned
  time). A failed move's error says how far the wheels got.
- `look_floor` / `look_ahead`: one-word camera positions for the two most
  used views (tilt -0.85 / level, pan 0).
- `scan`: 5 views at `vision.scan_pans`, stitched into one panorama with
  rotate scales, attached to the next step as an extra image.

## Removed from the prompts (contradicted by measurements)

- "Camera has really small FOV. Objects appear much closer than they really
  are." - the FOV is wide (~90°); the deceptive part is the low camera
  height, now explained in "Telling whether you moved" / "Judging distance".
- "tilt: 0 = center" - tilt 0 looks ~30° up; level is -0.5.
- "pan: -1.0 (180 degrees left) .. 1.0 (180 degrees right)" - kept in
  spirit, now with the 0.1 ≈ 18° scale and the own-body note.
- "In case of blurry image skip turn once ..." - replaced by the camera
  wait fix plus "check that the picture is sharp" in the body section.
- (second change set) "rotate ≈ 90 x (x_fraction - 0.4)" and the
  tilt -0.85 distance bands - replaced by the drawn scale and floor lines.
