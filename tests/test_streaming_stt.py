"""StreamingTranscriber logic, with a scripted fake Whisper and fake VAD.

The fake decoder knows what was "said" on an absolute timeline and returns
the words that fall inside the audio it is given, in buffer-relative time,
like real Whisper. Partial-word noise can be injected to check that a word
is only committed once two decodes agree.
"""

from __future__ import annotations

import numpy as np

from rnk_agent.config import STTConfig
from rnk_agent.streaming_stt import (
    SAMPLE_RATE,
    StreamingTranscriber,
    Word,
    WordDecoder,
    agreed_prefix,
    is_hallucination,
)


class ScriptedDecoder(WordDecoder):
    def __init__(self, script, transcriber_ref, unstable_last=False):
        self.script = [Word(t, s, e) for t, s, e in script]
        self.ref = transcriber_ref
        self.unstable_last = unstable_last
        self.calls = 0

    def decode(self, audio, prompt=""):
        self.calls += 1
        t0 = self.ref[0].buffer_start
        t1 = t0 + len(audio) / SAMPLE_RATE
        words = [Word(w.text, w.start - t0, w.end - t0) for w in self.script if w.start >= t0 - 0.01 and w.end <= t1]
        if self.unstable_last and words and self.calls % 2:
            # the word at the edge comes out differently every other decode
            last = words[-1]
            words[-1] = Word(last.text + "ь", last.start, last.end)
        return words


def make(script, speech, **cfg_overrides):
    """speech: absolute (start, end) regions in which someone talks."""
    cfg = STTConfig(**cfg_overrides)
    heard: list[str] = []
    ref: list[StreamingTranscriber] = []

    def vad(audio):
        t = ref[0]
        t0, t1 = t.buffer_start, t.buffer_end
        return [(max(s, t0) - t0, min(e, t1) - t0) for s, e in speech if e > t0 and s < t1]

    decoder = ScriptedDecoder(script, ref)
    tr = StreamingTranscriber(cfg, heard.append, decoder=decoder, vad=vad, log=lambda _: None)
    ref.append(tr)
    return tr, heard, decoder


def run(tr, seconds, step=1.0):
    chunk = np.zeros(int(SAMPLE_RATE * step), dtype=np.int16).tobytes()
    for _ in range(int(round(seconds / step))):
        tr.feed(chunk)
        tr._take_incoming()
        tr.step()


SENTENCE = [(" Я", 2.0, 2.2), (" вставляю", 2.3, 2.9), (" кубики", 3.0, 3.6), (" в", 3.8, 3.9),
            (" коробку", 4.0, 4.6)]


def test_phrase_spanning_many_steps_is_emitted_once_and_whole():
    tr, heard, _ = make(SENTENCE, [(2.0, 4.6)])
    run(tr, 8)
    assert heard == ["Я вставляю кубики в коробку"]


def test_no_speech_never_runs_whisper():
    tr, heard, decoder = make(SENTENCE, [])
    run(tr, 10)
    assert decoder.calls == 0
    assert heard == []
    # and the buffer doesn't grow without bound
    assert len(tr.buffer) / SAMPLE_RATE <= 1.5


def test_sentence_end_mid_speech_splits_without_losing_words():
    script = [(" Стой.", 2.0, 2.5), (" Я", 2.7, 2.8), (" здесь", 2.9, 3.4), (" робот", 3.5, 4.0),
              (" иди", 4.2, 4.5), (" сюда", 4.6, 5.0)]
    tr, heard, _ = make(script, [(2.0, 5.0)])
    run(tr, 9)
    assert heard == ["Стой.", "Я здесь робот иди сюда"]


def test_word_is_not_committed_until_two_decodes_agree():
    tr, heard, decoder = make(SENTENCE, [(2.0, 4.6)])
    decoder.unstable_last = True
    run(tr, 8)
    # the flickering edge word never leaks a wrong spelling into the output
    assert heard == ["Я вставляю кубики в коробку"]


def test_long_run_on_speech_is_forced_out_and_nothing_is_lost():
    words = [(f" слово{i}", 1.0 + i * 0.5, 1.4 + i * 0.5) for i in range(60)]  # 30 s of talk
    tr, heard, _ = make(words, [(1.0, 31.0)], max_buffer_s=8.0)
    run(tr, 36)
    assert len(heard) >= 3  # forced out in pieces, not one 30 s wait
    said = " ".join(heard).split()
    assert said == [f"слово{i}" for i in range(60)]


def test_hallucination_phrase_is_dropped():
    script = [(" Продолжение", 2.0, 2.6), (" следует...", 2.7, 3.2)]
    tr, heard, _ = make(script, [(2.0, 3.2)])
    run(tr, 6)
    assert heard == []


def test_helpers():
    a = [Word(" Привет,", 0, 1), Word(" робот", 1, 2)]
    b = [Word(" привет", 0, 1), Word(" работ", 1, 2)]
    assert agreed_prefix(a, b) == 1
    assert is_hallucination("Субтитры сделал DimaTorzok")
    assert not is_hallucination("Я вставляю кубики")
    assert is_hallucination("Спасибо.")
    assert not is_hallucination("Спасибо, робот, ты молодец")
