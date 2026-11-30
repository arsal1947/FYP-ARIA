"""Speech-to-text implementation using Groq Whisper API."""

import io
import logging
import wave
from typing import Optional
import numpy as np
from groq import Groq

from config.settings import get_settings

logger = logging.getLogger(__name__)


class GroqSTT:
    """Transcribes audio using Groq's high-speed Whisper LPU endpoints."""

    def __init__(self):
        self.settings = get_settings()
        self._client: Optional[Groq] = None

    def _get_client(self) -> Optional[Groq]:
        if self._client is None and self.settings.GROQ_API_KEY:
            try:
                self._client = Groq(api_key=self.settings.GROQ_API_KEY)
            except Exception as e:
                logger.error(f"Failed to initialize Groq client for STT: {e}")
        return self._client

    def audio_to_wav_bytes(self, audio_data: np.ndarray, sample_rate: int = 16000) -> bytes:
        """Convert numpy float32/int16 audio array to in-memory WAV byte stream."""
        # Convert float32 to int16 if necessary
        if audio_data.dtype == np.float32 or audio_data.dtype == np.float64:
            audio_int16 = (np.clip(audio_data, -1.0, 1.0) * 32767).astype(np.int16)
        else:
            audio_int16 = audio_data.astype(np.int16)

        wav_io = io.BytesIO()
        with wave.open(wav_io, "wb") as wf:
            wf.setnchannels(1)  # Mono
            wf.setsampwidth(2)  # 16-bit
            wf.setframerate(sample_rate)
            wf.writeframes(audio_int16.tobytes())

        wav_io.seek(0)
        return wav_io.read()

    async def transcribe(self, audio_bytes: bytes) -> str:
        """Send WAV audio bytes to Groq Whisper and return transcribed text."""
        client = self._get_client()
        if not client:
            logger.warning("Groq API key not set. STT cannot transcribe audio.")
            return ""

        try:
            # File tuple accepted by Groq API
            file_payload = ("audio.wav", audio_bytes, "audio/wav")
            transcription = client.audio.transcriptions.create(
                file=file_payload,
                model=self.settings.GROQ_WHISPER_MODEL,
                response_format="text",
                language="en"
            )
            return str(transcription).strip()
        except Exception as e:
            logger.error(f"Groq Whisper transcription failed: {e}")
            return ""


_stt_instance: Optional[GroqSTT] = None


def get_stt() -> GroqSTT:
    global _stt_instance
    if _stt_instance is None:
        _stt_instance = GroqSTT()
    return _stt_instance
