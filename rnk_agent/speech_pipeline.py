"""Wires the continuous audio feed and local STT into a background pipeline.

stt.mode "streaming" (default): the feed goes straight into
rnk_agent.streaming_stt.StreamingTranscriber, which decodes continuously and
emits phrases itself.

stt.mode "segmented" (older): VAD-based utterance segmentation then one STT
call per utterance, described below. It is that is fully independent of the
model/action loop's iteration cadence (see agent_loop.run_loop).

Audio flows: AudioStreamClient (socket) -> SpeechSegmenter.feed() (per
chunk received) -> finalized utterances are queued -> a dedicated worker
thread runs STT on each and hands the resulting transcript to
``on_transcript`` (typically MicrophoneInputChannel.push), so a slow
transcription never blocks the live audio feed or the model loop.
"""

from __future__ import annotations

import queue
import threading
from typing import Callable, Optional

from rnk_agent.audio_stream_client import AudioStreamClient
from rnk_agent.config import AudioStreamConfig, STTConfig, VADConfig
from rnk_agent.speech_segmenter import SpeechSegmenter
from rnk_agent.streaming_stt import StreamingTranscriber
from rnk_agent.stt import STTError, SpeechToText, WhisperSTT


class SpeechPipeline:
    def __init__(
        self,
        stream_config: AudioStreamConfig,
        vad_config: VADConfig,
        stt_config: STTConfig,
        on_transcript: Callable[[str], None],
        stt: Optional[SpeechToText] = None,
    ):
        self._stream_config = stream_config
        self._on_transcript = on_transcript
        self._stop_event = threading.Event()
        self._streaming: Optional[StreamingTranscriber] = None

        if stt_config.mode == "streaming" and stt is None:
            self._streaming = StreamingTranscriber(stt_config, on_transcript)
            self._client = AudioStreamClient(stream_config, on_chunk=self._streaming.feed)
            return
        if stt_config.mode not in ("streaming", "segmented"):
            raise ValueError(f"unknown stt.mode {stt_config.mode!r} (streaming or segmented)")

        self._stt = stt or WhisperSTT(stt_config)
        self._utterances: "queue.Queue[bytes]" = queue.Queue()
        self._segmenter = SpeechSegmenter(vad_config, stream_config, on_utterance=self._utterances.put)
        self._client = AudioStreamClient(stream_config, on_chunk=self._segmenter.feed)
        self._stt_thread = threading.Thread(target=self._stt_loop, name="rnk-stt", daemon=True)

    def start(self) -> None:
        if self._streaming is not None:
            self._streaming.start()
        else:
            self._stt_thread.start()
        self._client.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._streaming is not None:
            self._streaming.stop()
        self._client.stop()

    def is_connected(self) -> bool:
        """Whether the audio TCP stream is currently connected - False means
        heard_messages being empty is due to the feed being down, not silence."""
        return self._client.connected

    def _stt_loop(self) -> None:
        # load the model before the first utterance arrives (it can take
        # seconds); utterances heard meanwhile wait in the queue
        try:
            self._stt.warm_up()
        except Exception as exc:  # noqa: BLE001 - transcribe() reports it again per utterance
            print(f"[stt error] could not load the model up front: {exc}")
        while not self._stop_event.is_set():
            try:
                audio = self._utterances.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                text = self._stt.transcribe(audio, self._stream_config.sample_rate)
            except STTError as exc:
                print(f"[stt error] {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - must not kill this thread permanently
                print(f"[stt error] unexpected error: {exc}")
                continue
            if text:
                print(f'[speech] heard: "{text}"')
                self._on_transcript(text)
            else:
                print("[speech] utterance had no recognizable speech, discarding")
