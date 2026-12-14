"""Speech-to-text with a Whisper model that runs on this machine."""

import asyncio
import logging

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
MAX_SECONDS = 60


class Transcriber:
    """Loads the model on first use; "off" disables transcription."""

    def __init__(self, model: str = "base") -> None:
        self._name = model
        self._model = None
        self._lock = asyncio.Lock()  # one transcription at a time

    @property
    def enabled(self) -> bool:
        return self._name != "off"

    async def transcribe(self, samples: np.ndarray) -> str:
        """Words heard in mono audio sampled at SAMPLE_RATE ("" if none)."""
        async with self._lock:
            return await asyncio.to_thread(self._transcribe, samples)

    def _transcribe(self, samples: np.ndarray) -> str:
        if self._model is None:
            from faster_whisper import WhisperModel  # slow import, only when needed

            log.info("Loading Whisper model %r", self._name)
            self._model = WhisperModel(self._name, device="cpu", compute_type="int8")
        segments, _ = self._model.transcribe(
            samples[: SAMPLE_RATE * MAX_SECONDS],
            beam_size=5,
            condition_on_previous_text=False,
        )
        # On instrumental music Whisper tends to invent text; drop doubtful parts.
        return " ".join(
            segment.text.strip()
            for segment in segments
            if segment.no_speech_prob < 0.6 and segment.avg_logprob > -1.2
        )
