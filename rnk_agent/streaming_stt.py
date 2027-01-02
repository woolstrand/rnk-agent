"""Continuous speech-to-text over the live audio feed, without fixed chunks.

Why: segmenting by "speech started / speech ended" fails on this robot - the
room and the motors are loud enough that the segmenter never sees silence,
so phrases only closed at the 30 s cap. Fixed short windows would instead
cut words at their seams.

How (the LocalAgreement scheme of whisper_streaming):

  1. Audio accumulates in a rolling buffer.
  2. About once a second, Silero VAD checks the buffer for speech. No
     speech -> Whisper is not run at all (that is also what keeps Whisper
     from hallucinating "subtitles by ..." on noise).
  3. With speech, Whisper re-decodes the whole buffer with word timestamps.
     A word is committed once two consecutive decodes agree on it, so
     nothing is final while it may still change.
  4. The buffer is trimmed only behind committed text (at a finished
     phrase), so speech at a buffer edge is always still there for the
     next decode - no boundary can lose a word.
  5. A phrase is emitted when speech stops (end_silence_s of no speech) or
     a committed sentence ends; the rest of the hypothesis is committed
     when speech stops.

Latency is roughly one decode plus one step: ~2-3 s with mlx-whisper on an
M1 Pro GPU for large-v3-turbo.
"""

from __future__ import annotations

import abc
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from rnk_agent.config import STTConfig

SAMPLE_RATE = 16000

# phrases Whisper is known to invent on noise/silence (learned from subtitle
# credits in its training data); a phrase containing one is dropped
HALLUCINATIONS = (
    "субтитры",
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "редактор субтитров",
    "dimatorzok",
    "корректор",
)


@dataclass
class Word:
    text: str  # as Whisper gives it, usually with a leading space
    start: float  # seconds, absolute (since the stream started)
    end: float

    @property
    def key(self) -> str:
        """Comparison form: lowercase letters/digits only."""
        return re.sub(r"[^\w]", "", self.text.lower())


def join_words(words: list[Word]) -> str:
    return "".join(w.text for w in words).strip()


# whole phrases Whisper invents on noise; dropped only when said alone
HALLUCINATIONS_ALONE = ("спасибо", "спасибо за внимание", "пока", "продолжение")


def is_hallucination(text: str) -> bool:
    low = text.lower()
    bare = " ".join("".join(c if c.isalnum() else " " for c in low).split())
    return bare in HALLUCINATIONS_ALONE or any(h in low for h in HALLUCINATIONS)


def agreed_prefix(previous: list[Word], current: list[Word]) -> int:
    """Number of leading words two consecutive decodes agree on."""
    n = 0
    for a, b in zip(previous, current):
        if not a.key or a.key != b.key:
            break
        n += 1
    return n


# -- decoders -----------------------------------------------------------------


class WordDecoder(abc.ABC):
    """Whisper with word timestamps. Times are relative to the audio given."""

    @abc.abstractmethod
    def decode(self, audio: np.ndarray, prompt: str = "") -> list[Word]:
        """audio: float32 mono 16 kHz in [-1, 1]."""

    def warm_up(self) -> None:
        self.decode(np.zeros(SAMPLE_RATE, dtype=np.float32))


def _segment_ok(avg_logprob: float, compression_ratio: float, config: STTConfig) -> bool:
    return avg_logprob >= config.min_avg_logprob and compression_ratio <= config.max_compression_ratio


class MlxWhisperDecoder(WordDecoder):
    """mlx-whisper: runs on the Apple Silicon GPU."""

    def __init__(self, config: STTConfig):
        import mlx_whisper  # noqa: F401 - fail early if missing

        self._config = config
        size = config.model_size
        self._repo = size if "/" in size else f"mlx-community/whisper-{size}"

    def decode(self, audio: np.ndarray, prompt: str = "") -> list[Word]:
        import mlx_whisper

        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self._repo,
            language=self._config.language or None,
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=prompt or None,
        )
        words = []
        for seg in result.get("segments", []):
            if not _segment_ok(seg.get("avg_logprob", 0.0), seg.get("compression_ratio", 0.0), self._config):
                continue
            words += [Word(w["word"], float(w["start"]), float(w["end"])) for w in seg.get("words", [])]
        return words


class FasterWhisperDecoder(WordDecoder):
    """faster-whisper (CTranslate2) on the CPU: slower, but works anywhere."""

    def __init__(self, config: STTConfig):
        from faster_whisper import WhisperModel

        self._config = config
        self._model = WhisperModel(config.model_size, device=config.device, compute_type=config.compute_type)

    def decode(self, audio: np.ndarray, prompt: str = "") -> list[Word]:
        segments, _ = self._model.transcribe(
            audio,
            language=self._config.language or None,
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=prompt or None,
        )
        words = []
        for seg in segments:
            if not _segment_ok(seg.avg_logprob, seg.compression_ratio, self._config):
                continue
            words += [Word(w.word, float(w.start), float(w.end)) for w in (seg.words or [])]
        return words


def make_decoder(config: STTConfig) -> WordDecoder:
    if config.engine == "mlx-whisper":
        return MlxWhisperDecoder(config)
    if config.engine == "faster-whisper":
        return FasterWhisperDecoder(config)
    raise ValueError(f"unknown stt.engine {config.engine!r} (mlx-whisper or faster-whisper)")


# -- voice activity -------------------------------------------------------------


def silero_speech(audio: np.ndarray) -> list[tuple[float, float]]:
    """Speech regions (seconds, relative) found by Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    regions = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=200))
    return [(r["start"] / SAMPLE_RATE, r["end"] / SAMPLE_RATE) for r in regions]


# -- the streaming transcriber --------------------------------------------------


class StreamingTranscriber:
    """Feed raw PCM with feed(); finished phrases go to on_transcript(text).

    All decoding happens on one worker thread, so feed() never blocks the
    audio feed. vad and decoder are injectable for tests.
    """

    def __init__(
        self,
        config: STTConfig,
        on_transcript: Callable[[str], None],
        decoder: Optional[WordDecoder] = None,
        vad: Callable[[np.ndarray], list[tuple[float, float]]] = silero_speech,
        log: Callable[[str], None] = print,
    ):
        self._config = config
        self._on_transcript = on_transcript
        self._decoder = decoder
        self._vad = vad
        self._log = log

        self._lock = threading.Lock()
        self._incoming = bytearray()
        self._new_samples = 0  # buffered since the last step
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="rnk-stt-stream", daemon=True)

        self.buffer = np.zeros(0, dtype=np.float32)
        self.buffer_start = 0.0  # absolute time of buffer[0]
        self.committed: list[Word] = []  # committed, not yet emitted
        self.committed_until = 0.0
        self.hypothesis: list[Word] = []  # last decode, after the committed words
        self.last_text = ""  # previous emitted phrase, used as the decode prompt

    # -- feeding ------------------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def feed(self, pcm: bytes) -> None:
        with self._lock:
            self._incoming += pcm

    def _take_incoming(self) -> None:
        with self._lock:
            data, self._incoming = bytes(self._incoming), bytearray()
        if len(data) % 2:
            data = data[:-1]  # never happens with whole 16-bit samples
        if data:
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            self.buffer = np.concatenate([self.buffer, samples])
            self._new_samples += len(samples)

    @property
    def buffer_end(self) -> float:
        return self.buffer_start + len(self.buffer) / SAMPLE_RATE

    # -- worker -------------------------------------------------------------------

    def _run(self) -> None:
        try:
            if self._decoder is None:
                self._log(f"[stt] loading {self._config.engine} model '{self._config.model_size}'...")
                self._decoder = make_decoder(self._config)
            self._decoder.warm_up()
            self._log("[stt] model loaded, streaming transcription on")
        except Exception as exc:  # noqa: BLE001 - report, and stay down
            self._log(f"[stt error] could not load the model: {exc}")
            return
        while not self._stop.is_set():
            self._take_incoming()
            if self._new_samples / SAMPLE_RATE < self._config.step_s:
                self._stop.wait(0.1)
                continue
            self._new_samples = 0
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - one bad step must not end transcription
                self._log(f"[stt error] {exc!r}")
                self._reset_after_error()

    def _reset_after_error(self) -> None:
        self.committed, self.hypothesis = [], []
        self._trim_to(self.buffer_end - self._config.pre_roll_s)

    def step(self) -> None:
        """One decode cycle over the current buffer (the worker calls this)."""
        cfg = self._config
        if len(self.buffer) == 0:
            return
        speech = self._vad(self.buffer)
        if not speech:
            # speech is over (or never was): the pending hypothesis is final
            self.committed += self.hypothesis
            self.hypothesis = []
            self._finish_phrase()
            self._trim_to(self.buffer_end - cfg.pre_roll_s)
            return

        # decode from just before the first speech: the noise before it only
        # costs time and invites hallucinations
        first = max(0.0, speech[0][0] - cfg.pre_roll_s)
        self._trim_to(self.buffer_start + first)

        words = [
            Word(w.text, w.start + self.buffer_start, w.end + self.buffer_start)
            for w in self._decoder.decode(self.buffer, prompt=self.last_text[-200:])
        ]
        words = [w for w in words if w.end > self.committed_until + 0.05]

        silence = self.buffer_end - (self.buffer_start + speech[-1][1])
        if silence >= cfg.end_silence_s:
            # speech is over: everything heard is final
            self.committed += words
            self.hypothesis = []
            self._finish_phrase()
            self._trim_to(self.buffer_end - cfg.pre_roll_s)
            return

        n = agreed_prefix(self.hypothesis, words)
        if n:
            self.committed += words[:n]
            self.committed_until = words[n - 1].end
        self.hypothesis = words[n:]

        ends = [i for i, w in enumerate(self.committed) if re.search(r"[.!?…]$", w.text.strip())]
        if ends:
            # a committed sentence is complete: emit it, keep what follows
            cut = ends[-1] + 1
            rest, self.committed = self.committed[cut:], self.committed[:cut]
            boundary = self.committed[-1].end
            self._finish_phrase()
            self.committed = rest
            self._trim_to(boundary)
        elif len(self.buffer) / SAMPLE_RATE > cfg.max_buffer_s:
            # a long run-on: commit what is not at the very end and move on
            cut = self.buffer_end - cfg.pre_roll_s * 4
            early = [w for w in self.hypothesis if w.end <= cut]
            if early:
                self.committed += early
                self.committed_until = early[-1].end
                self.hypothesis = self.hypothesis[len(early):]
            self._finish_phrase()
            self._trim_to(max(self.committed_until, self.buffer_end - cfg.max_buffer_s / 2))

    def _finish_phrase(self) -> None:
        words, self.committed = self.committed, []
        if words:
            self.committed_until = max(self.committed_until, words[-1].end)
        text = join_words(words)
        if not text:
            return
        if is_hallucination(text):
            self._log(f'[speech] dropped likely hallucination: "{text}"')
            return
        self.last_text = text
        self._log(f'[speech] heard: "{text}"')
        self._on_transcript(text)

    def _trim_to(self, t: float) -> None:
        """Drop buffered audio before absolute time t."""
        drop = int(round((t - self.buffer_start) * SAMPLE_RATE))
        if drop <= 0:
            return
        drop = min(drop, len(self.buffer))
        self.buffer = self.buffer[drop:]
        self.buffer_start += drop / SAMPLE_RATE
