"""Config loading for rnk-agent.

Reads config.yaml (falls back to config.example.yaml if it doesn't exist
yet, so a fresh checkout still runs) and exposes it as plain dataclasses.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.yaml"
EXAMPLE_CONFIG_PATH = REPO_ROOT / "config.example.yaml"


@dataclass
class PlatformConfig:
    base_url: str = "http://192.168.1.20:5000"
    request_timeout_s: float = 10.0
    snapshot_scaled: bool = True
    poll_interval_s: float = 0.5
    poll_timeout_s: float = 60.0


@dataclass
class TTSConfig:
    """Local speech synthesis (macOS `say`), used by PlatformClient.say()."""

    # empty = macOS's default system voice
    voice: str = ""
    # voice used instead when the text is mostly Cyrillic (the default
    # English voices can't read Russian); empty = always use `voice`
    cyrillic_voice: str = "Milena"
    # words per minute; None = macOS's default rate
    rate: int | None = None
    timeout_s: float = 30.0


@dataclass
class LLMConfig:
    base_url: str = "http://localhost:1234/v1"
    model: str = "auto"
    api_key: str = "lm-studio"
    temperature: float = 0.2
    max_tokens: int = 600
    request_timeout_s: float = 120.0


@dataclass
class AudioStreamConfig:
    """Continuous raw-PCM audio feed from the rnk-rpi (see rnk-rpi's
    app/audio/capture_constants.py - sample_rate/channels/sample_width must
    match what's configured there)."""

    host: str = "192.168.1.20"
    port: int = 5001
    sample_rate: int = 16000
    channels: int = 1
    sample_width: int = 2
    connect_timeout_s: float = 5.0
    reconnect_interval_s: float = 2.0
    # reconnect when the connection is open but no audio has arrived for this
    # long (the Pi streams continuously, so silence means a dead connection)
    data_timeout_s: float = 8.0
    recv_bytes: int = 4096


@dataclass
class VADConfig:
    """Speech start/end detection over the continuous audio feed, see
    rnk_agent.speech_segmenter."""

    # webrtcvad aggressiveness: 0 (least aggressive, more false positives)
    # .. 3 (most aggressive) - 3 filters out background noise (footsteps,
    # appliance humming, ...) much better than lower settings
    aggressiveness: int = 3
    frame_ms: int = 20
    # rolling buffer kept before speech is detected, so an utterance keeps
    # the audio right before it was flagged as speech
    pre_roll_ms: int = 300
    # consecutive speech-classified audio needed to trigger an utterance start
    # - kept generous so brief noise bursts (a footstep, a door) don't start one
    speech_start_ms: int = 300
    # minimum loudness (dBFS, 0 = full scale) for a frame to ever count as
    # speech, regardless of what webrtcvad says - filters out quiet but
    # broadband background noise (appliance humming, etc.) a sensitive mic
    # picks up. Raise (toward 0) if quiet noise still triggers false starts;
    # lower (more negative) if quiet speech is being ignored.
    min_speech_dbfs: float = -40.0
    # consecutive silence needed to finalize an utterance - keep this
    # generous enough that a short mid-sentence pause doesn't cut it short
    silence_hangover_ms: int = 800
    # safety cap so a single utterance can't grow unbounded
    max_utterance_s: float = 30.0


@dataclass
class STTConfig:
    """Local speech-to-text, see rnk_agent.streaming_stt (mode "streaming")
    and rnk_agent.stt (mode "segmented")."""

    # "mlx-whisper" (Apple Silicon GPU) or "faster-whisper" (CPU)
    engine: str = "mlx-whisper"
    # whisper size ("large-v3-turbo", "small", ...); for mlx-whisper a full
    # Hugging Face repo ("mlx-community/...") also works
    model_size: str = "large-v3-turbo"
    # "ru", "en", ... or "" to auto-detect
    language: str = "ru"
    # faster-whisper only
    device: str = "cpu"
    compute_type: str = "int8"
    # "streaming": continuous decoding with word agreement (no fixed chunks);
    # "segmented": the older VAD segmenter (see the vad section), which
    # closes a phrase only on silence and always uses faster-whisper
    mode: str = "streaming"
    # streaming: seconds of new audio between decodes
    step_s: float = 1.0
    # streaming: audio kept before detected speech
    pre_roll_s: float = 0.5
    # streaming: no speech for this long ends a phrase
    end_silence_s: float = 0.8
    # streaming: longest buffer re-decoded before forcing a phrase out
    max_buffer_s: float = 15.0
    # drop decoded segments Whisper itself is unsure of (likely noise)
    min_avg_logprob: float = -1.0
    max_compression_ratio: float = 2.4


@dataclass
class LoopConfig:
    interval_s: float = 1.0
    # extra pause after a ptz_absolute/ptz_relative/ptz_home action, on top of
    # interval_s - the platform reports "not moving" a bit before the camera
    # has actually visually settled, so the next snapshot can still be stale
    camera_settle_extra_s: float = 1.0
    max_iterations: int = 0
    log_dir: str = "logs"
    # where todo.json / observations.json (agent scratch state) are persisted
    state_dir: str = "state"
    system_prompt_path: str = "prompts/system_prompt.txt"
    # sub-prompts for the %%TODO%%/%%OBSERVATIONS%%/%%CAMERA%%/%%TIME%%
    # placeholders in system_prompt_path - each is substituted with its
    # rendered section, or "" if that section has nothing to show
    # %%BODY%%: static facts about the robot's body/camera (measured, see
    # field_notes/), shared by all system prompt variants
    body_section_path: str = "prompts/sections/body.txt"
    pose_section_path: str = "prompts/sections/pose.txt"
    todo_section_path: str = "prompts/sections/todo.txt"
    observations_section_path: str = "prompts/sections/observations.txt"
    camera_section_path: str = "prompts/sections/camera.txt"
    time_section_path: str = "prompts/sections/time.txt"


@dataclass
class DashboardConfig:
    """Local web dashboard for browsing steps, see rnk_agent.web.server."""

    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8770


@dataclass
class VisionConfig:
    """How the model sees: the distance overlay (drawn by the rnk-rpi, see
    its GET /rnk/camera/snapshot?overlay=true) and the look/scan actions."""

    # start with the overlay on; the dashboard can switch it at runtime
    annotate_frames: bool = True
    # also save the plain frame next to the overlaid one (costs a second
    # snapshot per step, ~1 s on the Pi)
    keep_raw_frames: bool = False
    look_floor_tilt: float = -0.85
    look_ahead_tilt: float = -0.507  # level
    scan_pans: list[float] = field(default_factory=lambda: [-0.8, -0.4, 0.0, 0.4, 0.8])
    scan_tilt: float = -0.5


#: VisionConfig keys from before the camera model moved to the rnk-rpi
#: (app/camera/overlay.py); ignored with a note so old config.yaml files load.
_RETIRED_VISION_KEYS = {"f_px", "height_cm", "edge_offset_cm", "tilt_level",
                        "tilt_deg_per_unit", "pan_deg_per_unit", "axis_x"}


def _vision_config(raw: dict) -> VisionConfig:
    raw = dict(raw or {})
    retired = sorted(k for k in raw if k in _RETIRED_VISION_KEYS)
    if retired:
        print(f"[config] vision: ignoring {', '.join(retired)} - the camera model now lives "
              "in the rnk-rpi (app/camera/constants.py, OVERLAY_*)")
        for key in retired:
            raw.pop(key)
    return VisionConfig(**raw)


@dataclass
class AppConfig:
    platform: PlatformConfig = field(default_factory=PlatformConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    loop: LoopConfig = field(default_factory=LoopConfig)
    audio_stream: AudioStreamConfig = field(default_factory=AudioStreamConfig)
    vad: VADConfig = field(default_factory=VADConfig)
    stt: STTConfig = field(default_factory=STTConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    vision: VisionConfig = field(default_factory=VisionConfig)


def load_config(path: Path | None = None) -> AppConfig:
    config_path = path or DEFAULT_CONFIG_PATH

    if not config_path.exists():
        if EXAMPLE_CONFIG_PATH.exists():
            shutil.copy(EXAMPLE_CONFIG_PATH, config_path)
            print(f"No config.yaml found - created one from config.example.yaml at {config_path}")
        else:
            raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path, "r") as f:
        raw = yaml.safe_load(f) or {}

    return AppConfig(
        tts=TTSConfig(**raw.get("tts", {})),
        platform=PlatformConfig(**raw.get("platform", {})),
        llm=LLMConfig(**raw.get("llm", {})),
        loop=LoopConfig(**raw.get("loop", {})),
        audio_stream=AudioStreamConfig(**raw.get("audio_stream", {})),
        vad=VADConfig(**raw.get("vad", {})),
        stt=STTConfig(**raw.get("stt", {})),
        dashboard=DashboardConfig(**raw.get("dashboard", {})),
        vision=_vision_config(raw.get("vision", {})),
    )
