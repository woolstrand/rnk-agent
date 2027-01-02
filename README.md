# rnk-agent

API used for this project:

| Method | Path                    | Description                                                  |
|--------|-------------------------|---------------------------------------------------------------|
| POST   | `/rnk/schedule`         | Enqueue a command: `{"move": <cm>}` or `{"rotate": <deg>}`    |
| GET    | `/rnk/schedule`         | Inspect the queue (running + pending commands)                |
| POST   | `/rnk/stop`             | Halt the motors immediately and clear the queue                |
| POST   | `/rnk/camera/ptz/absolute` | Move the camera to an absolute pan/tilt/zoom position       |
| POST   | `/rnk/camera/ptz/relative` | Move the camera by a pan/tilt/zoom delta                    |
| POST   | `/rnk/camera/ptz/stop`  | Stop any in-progress camera movement                           |
| POST   | `/rnk/camera/home`      | Reset the camera to its home/center position                   |
| GET    | `/rnk/camera/status`    | Current camera PTZ position + capabilities                     |
| GET    | `/rnk/camera/snapshot`  | Capture a single JPEG frame from the camera's RTSP stream       |

Commands are executed **strictly one by one**, in the order received, by a
single worker thread. After every command the motors are stopped, so the
platform is never left moving on its own.

For move command: <cm> can be positive and negative

For rotate command: degrees can be positive and negative

Temporary limitation: NEVER call stop command as it locks robot down until reboot

Absoulte PTZ payload: {"pan": 0.5, "tilt": -0.2, "zoom": 0.3}. zoom is optional (does not work for current camera)

Relative PTZ payload format is the same, but the values are relative.

Home command: empty payload

Status sample response:
```json
{
  "pan": 0.5,
  "tilt": -0.2,
  "zoom": 0.3,
  "moving": false,
  "capabilities": {"absolute": true, "relative": true, "home": true}
}
```

/rnk/camera/snapshot?scaled=true returns low res snapshot (640x480)
/rnk/camera/snapshot returns full scale snapshot (1920x1080)

Server IP for now is 192.168.1.20. It should be stored in config.

## Distance overlay on frames

The model's frames carry distance and direction marks (floor lines at
25/50/100/200 cm, a "rotate by" scale, the straight-ahead line, a caption),
drawn by the rnk-rpi from its camera model (`GET /rnk/camera/snapshot?
overlay=true`; see the rnk-rpi README, "Distance overlay"). The same marks
show in the web control panel and in test-run snapshots.

- `vision.annotate_frames` in `config.yaml`: overlay on at start.
- Dashboard: the **Overlay** button switches it while the loop runs (from
  the next step). The prompt's instructions follow it: with the overlay
  off the model gets plain-picture rules of thumb instead of "read the
  yellow lines".
- Re-fit the camera model with `tools/fit_camera_model.py`; it prints the
  rnk-rpi constants to paste into `app/camera/constants.py`.

Scenarios (hunt, companion) and switching between them: [scenarios/README.md](scenarios/README.md).

## Hunt game (`tools/hunt.py`)

A sci-fi chase game for kids. The script is the robot's reflexes: it finds
people in the live camera stream and chases them, fast and silently. A
supervisor (Claude) watches it, does all the talking and steers it.

```bash
# the rnk-server control panel must be running (its go2rtc serves the stream)
.venv/bin/python -u tools/hunt.py --minutes 5      # Ctrl-C ends it early
.venv/bin/python -u tools/hunt.py --dry-run        # see, don't drive
```

- Frames: the camera's RTSP stream via go2rtc (`rtsp://localhost:8554/cam1`),
  decoded by ffmpeg; people found with Apple Vision (macOS, ~10 ms/frame).
- Decisions wait for a settled frame after each motion: the video reaches
  the Mac ~1.4 s late and then needs ~2 s to sharpen after a big scene
  change, so deciding sooner saw stale, smeared frames (the robot spun in
  place and missed a player right in front, 2027-01-02). About one
  decision per 2-3 s.
- Distance (feet row) and direction (column) come from the rnk-rpi's overlay
  geometry (`GET /rnk/camera/overlay?lines=...`), so it uses the same camera
  model as every overlay. The camera stays at pan 0, tilt -0.55.
- Chasing (preferred player if visible, else the nearest): within 15 deg
  lunge at once; within 70 deg turn and lunge in one go (no fresh frame in
  between); beyond that only turn. Lunges are 20-120 cm with the rnk-rpi's
  "sport" motion profile at full speed, aiming 10 cm past the feet (the
  platform is soft and weak; there is no stop-short rule).
- Touch = a lunge at someone within 55 cm that really moved (8+ cm) before
  the wheels felt contact or stalled, and the player then moves (if the
  "player" stays put after the bump it is an obstacle: its colours are
  ignored for 30 s and the robot turns away).
- Tag = a lunge without a bump after which the next settled frame still
  shows the chased player's feet within 25 cm, less than 35 deg off
  centre. Only registered players can be tagged, not "?" detections. Kids
  dodge faster than the video can show, so bumps alone almost never
  scored (0 points in three games). Same player: one touch or tag per 6 s.
- Camera blocked (dark/flat frame): back off 25 cm first.
- Players are told apart by clothing colours (`rnk_agent/hunt/appearance.py`).
  Known players are kept in `state/hunt/players.json`; a new one gets an id
  (P1, P2, ...) after 3 consistent sightings, for the supervisor to name.

Supervisor interface (`state/hunt/`, see `rnk_agent/hunt/controller.py`):

- `events.jsonl`: one JSON object per event, flushed at once: `start`,
  `chase`, `search`, `new_player`, `touch`, `touch_ignored`, `tag`, `tag_ignored`, `miss`,
  `obstacle`, `blocked`, `stall`, `motion_error`, `control`, `renamed`, `end`.
- `status.json`: score, current chase, counters, players; every cycle.
- `latest.jpg`: the last decision frame with the chosen box.
- `control.json`: re-read when it changes: `paused`, `stop`, `speed`,
  `max_lunge_cm`, `prefer` (codename), `ignore` (codenames), `rename`
  (`{"P1": "Комета"}`).
- Speech: the supervisor speaks with `tools/say.py --log state/hunt/said.jsonl`
  in its own process, so talking never holds up a motion, and hears the
  players through `tools/listen.py` (`heard.jsonl`).

Field notes (2026-12-30, first games):

- With "turn if more than 10 deg off, then look again" the robot mostly
  rotated on the spot: kids never stay centred. Hence turn-and-lunge.
- Short lunges (12 cm) never got up to speed, stalled at the start and were
  counted as touches although nobody was touched. Hence the 20 cm minimum
  and the travel requirement for a touch.
- Капитан Борода and Красный Дракон (both dark with red) are sometimes
  confused; the kids (red plaid vs grey-green) are told apart reliably.
- Starting among dining chairs costs a lot of search turning: start the
  game in open floor.
- The detector took a chair for a player; the robot rammed it again and
  again and scored each bump. Hence the stillness check after a bump.
- Scripted phrases (a few per event) repeated constantly; speech moved to
  the supervisor, who reacts to what actually happens.

## Voice output (text -> speech -> robot speaker)

The `say` action synthesizes speech on the Mac (`rnk_agent.tts`, macOS
`say`; mostly-Cyrillic text uses `tts.cyrillic_voice`, Milena by default)
and uploads the audio to the rnk-rpi (`POST /rnk/audio/play`). The Pi plays
it on PipeWire's default sink: the paired Bluetooth speaker when it is
connected, otherwise its built-in output. `GET /rnk/audio/output` (and
`PlatformClient.audio_output()`) tells which one.

To speak from the command line, e.g. during test runs:

```bash
.venv/bin/python tools/say.py "Hello, I am RNK"
.venv/bin/python tools/say.py --check      # just show the output device
```

## Voice input (speech -> text -> agent)

The agent continuously receives raw microphone audio streamed by rnk-rpi
over a plain TCP socket (`audio_stream` in `config.yaml`, matching
rnk-rpi's `app/audio/capture_constants.py`), independent of the
perceive/decide/act loop above:

1. `rnk_agent.audio_stream_client.AudioStreamClient` connects to the Pi and
   reconnects automatically if the connection drops (connection status is
   printed, e.g. `[audio] connected to ...` / `[audio] could not connect...`).
   The Pi streams continuously, so a connection that stays open but silent
   for `audio_stream.data_timeout_s` (8 s) is treated as dead and reopened:
   after a Pi reboot the old connection never errors out on its own.
2. `rnk_agent.streaming_stt.StreamingTranscriber` (`stt.mode: streaming`)
   transcribes continuously, without fixed chunks:
   - about once a second (`stt.step_s`) Silero VAD checks the rolling
     buffer; without speech Whisper isn't run at all, which is also what
     stops it hallucinating ("Субтитры сделал ...") on noise;
   - with speech, Whisper (`stt.engine: mlx-whisper`, large-v3-turbo on the
     Apple Silicon GPU, ~0.6 s per decode) re-decodes the buffer with word
     timestamps, and a word is final once two decodes in a row agree on it;
   - the buffer is trimmed only behind finished text, so speech at a buffer
     edge is never lost;
   - a phrase is emitted when speech stops for `stt.end_silence_s` (0.8 s)
     or a sentence ends, at most `stt.max_buffer_s` (15 s) in;
   - segments Whisper itself rates as unlikely, and known phantom phrases,
     are dropped.
   Latency: about 2-3 s after the speaker stops.
3. The resulting text is pushed into the same `MicrophoneInputChannel` used
   for typed stdin input, so it shows up to the model as something
   "overheard" on its next step exactly like typed lines do.

Why not the older segmenter (`stt.mode: segmented`, `speech_segmenter.py`,
webrtcvad + faster-whisper per utterance, still available): the room and
the motors stay above its loudness threshold, so it never saw silence and
phrases only closed at the 30 s cap.

This whole pipeline (`rnk_agent.speech_pipeline.SpeechPipeline`) runs on
background threads and is independent of `agent_loop`'s iteration cadence.
`tools/listen.py` runs the same pipeline on its own and logs phrases to
`state/hunt/heard.jsonl` for a supervisor; `tools/say.py --log` records
what the robot said, so the listener can flag its own voice as `echo`.

Tests (run on the Mac): `.venv/bin/python -m pytest tests`.

STT/VAD engines are behind small interfaces (`SpeechToText` in `stt.py`,
`AudioSource` on the rnk-rpi side) so they can be swapped out later without
touching the rest of the pipeline.