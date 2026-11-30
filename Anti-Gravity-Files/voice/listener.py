"""Continuous microphone listener with wake word detection and Voice Activity Detection (VAD)."""

import asyncio
import logging
import re
from typing import List, Optional, Tuple
import numpy as np

try:
    import sounddevice as sd
except ImportError:
    sd = None

from config.settings import get_settings
from voice.stt import GroqSTT, get_stt

logger = logging.getLogger(__name__)


class VoiceListener:
    """Listens to microphone input for wake words, commands, and detects speech boundaries."""

    def __init__(self, sample_rate: int = 16000, chunk_duration: float = 0.5):
        self.settings = get_settings()
        self.stt: GroqSTT = get_stt()
        self.sample_rate = sample_rate
        self.chunk_size = int(sample_rate * chunk_duration)
        self.wake_word = self.settings.WAKE_WORD.lower()
        self.wake_variants = [v.lower() for v in self.settings.WAKE_WORD_VARIANTS]
        self.all_wake_triggers = list(set([self.wake_word] + self.wake_variants))

        # Build regex for wake word matching
        escaped_triggers = [re.escape(w) for w in self.all_wake_triggers]
        self.wake_regex = re.compile(r"\b(" + "|".join(escaped_triggers) + r")\b[,:]?\s*(.*)", re.IGNORECASE)

    def calculate_rms(self, audio_chunk: np.ndarray) -> float:
        """Calculate Root Mean Square (RMS) energy level of an audio chunk."""
        if len(audio_chunk) == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(audio_chunk))))

    def is_silent(self, audio_chunk: np.ndarray, threshold: float = 0.015) -> bool:
        """Check if audio chunk energy is below silence threshold."""
        return self.calculate_rms(audio_chunk) < threshold

    def extract_wake_and_command(self, transcript: str) -> Tuple[bool, Optional[str]]:
        """
        Check if transcript contains wake word.
        Returns: (has_wake_word: bool, remaining_command: Optional[str])
        Example: "Aria, open YouTube" -> (True, "open YouTube")
                 "Aria" -> (True, None)
                 "Hello world" -> (False, None)
        """
        if not transcript:
            return False, None

        match = self.wake_regex.search(transcript.strip())
        if match:
            remaining = match.group(2).strip()
            return True, remaining if remaining else None

        return False, None

    async def record_phrase(
        self,
        max_duration: float = 12.0,
        silence_timeout: float = 1.2,
        speech_threshold: float = 0.015
    ) -> Optional[bytes]:
        """
        Record audio from microphone until silence is detected after speech or max_duration reached.
        Returns WAV audio bytes.
        """
        if sd is None:
            logger.warning("sounddevice not available.")
            return None

        audio_buffer: List[np.ndarray] = []
        speech_detected = False
        silent_chunks_count = 0
        chunks_for_silence = int(silence_timeout / (self.chunk_size / self.sample_rate))
        total_chunks = int(max_duration / (self.chunk_size / self.sample_rate))

        loop = asyncio.get_running_loop()

        def audio_callback(indata, frames, time_info, status):
            if status:
                logger.debug(f"Audio status: {status}")
            audio_buffer.append(indata.copy().flatten())

        try:
            with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32", callback=audio_callback):
                for _ in range(total_chunks):
                    await asyncio.sleep(self.chunk_size / self.sample_rate)

                    if not audio_buffer:
                        continue

                    latest_chunk = audio_buffer[-1]
                    rms = self.calculate_rms(latest_chunk)

                    if rms >= speech_threshold:
                        speech_detected = True
                        silent_chunks_count = 0
                    elif speech_detected:
                        silent_chunks_count += 1
                        if silent_chunks_count >= chunks_for_silence:
                            # User stopped speaking
                            break

            if not audio_buffer or not speech_detected:
                return None

            concatenated = np.concatenate(audio_buffer)
            return self.stt.audio_to_wav_bytes(concatenated, sample_rate=self.sample_rate)

        except Exception as e:
            logger.error(f"Microphone recording error: {e}")
            return None

    async def listen_for_command(self, timeout: float = 8.0) -> Optional[str]:
        """Record audio after wake word and transcribe via Whisper."""
        wav_bytes = await self.record_phrase(max_duration=timeout)
        if not wav_bytes:
            return None

        return await self.stt.transcribe(wav_bytes)


_listener_instance: Optional[VoiceListener] = None


def get_listener() -> VoiceListener:
    global _listener_instance
    if _listener_instance is None:
        _listener_instance = VoiceListener()
    return _listener_instance
