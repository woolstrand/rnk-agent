# Prompts

| File | Role |
|---|---|
| `system_prompt.txt` | Main system prompt (autonomous agent persona). Used by default (`loop.system_prompt_path`). |
| `system_prompt_tomo.txt` | Persona variant; same tools/body sections. |
| `sections/body.txt` | `%%BODY%%` - measured facts about the robot's body, camera and motion. Static, shared by both prompts. |
| `sections/camera.txt` | `%%CAMERA%%` - current pan/tilt, filled in every step. |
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
| every 10° of rotation ≈ 1/9 of the picture width | ~7.3 px/deg on 640 px |
| pan 0.1 ≈ 18°, ±1 = behind you, own body visible at \|pan\| > 0.6 | frames 008-010, 053-056 (agent pan convention: positive = right; the raw rnk-rpi pan is the opposite sign) |
| tilt -0.5 = level, 0 ≈ 30° up, -0.85 = lowest with own front edge visible | tilt series 001-005, horizon at tilt -0.45 (011), platform edge 036-050 |
| front edge + arrow at ~40% from the left marks straight ahead | arrow at x ≈ 250 of 640 at pan 0 (036-050) |
| floor-contact distance bands at tilt -0.85 (edge / lower half / middle / upper third = touching / <25 cm / ~50 cm / ~1 m) | backing away from the bin 5-100 cm with encoder-measured steps (038-051) |
| rotate ≈ 90 x (x_fraction - 0.4) to face something | FOV + arrow offset above |
| rotations accurate to a few degrees; forward moves drift right a few degrees | controller logs in `log.jsonl` (rotate 18-180° within 1-3°; left wheel coasts +7..+22 ticks forward) |
| bumping light objects causes no error | contact with the bin, step 13 in `log.jsonl` |
| look from two positions when counting | chair count went 5 -> 6 -> 7 as the viewpoint changed |
| blurred picture after a large camera move | mid-pan frames 052, 055-057; the agent now also waits for the reported position to reach the target (`PlatformClient.wait_until_camera_idle`) |

## Removed from the prompts (contradicted by measurements)

- "Camera has really small FOV. Objects appear much closer than they really
  are." - the FOV is wide (~90°); the deceptive part is the low camera
  height, now explained in "Telling whether you moved" / "Judging distance".
- "tilt: 0 = center" - tilt 0 looks ~30° up; level is -0.5.
- "pan: -1.0 (180 degrees left) .. 1.0 (180 degrees right)" - kept in
  spirit, now with the 0.1 ≈ 18° scale and the own-body note.
- "In case of blurry image skip turn once ..." - replaced by the camera
  wait fix plus "check that the picture is sharp" in the body section.
