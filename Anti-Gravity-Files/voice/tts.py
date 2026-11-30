"""Text-to-speech implementation using edge-tts with audio playback and barge-in."""

import asyncio
import io
import logging
import os
import re
import tempfile
import wave
from typing import Optional
import edge_tts
import numpy as np
import pygame

from config.settings import get_settings
from core.safety import SafetyChecker, get_safety_checker

logger = logging.getLogger(__name__)


class EdgeTTSPlayer:
    """Generates natural voice responses using Microsoft Edge TTS and plays them asynchronously."""

    def __init__(self):
        self.settings = get_settings()
        self.safety: SafetyChecker = get_safety_checker()
        self.last_spoken_text: str = ""
        self._is_playing: bool = False
        self._init_mixer()

    def _init_mixer(self):
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=24000, size=-16, channels=2, buffer=512)
        except Exception as e:
            logger.error(f"Failed to initialize pygame mixer: {e}")

    def generate_beep_wav(self, freq: float = 880.0, duration: float = 0.15, sample_rate: int = 24000) -> bytes:
        """Generate a short pleasant acknowledgement tone."""
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Apply smooth fade in/out envelope
        envelope = np.sin(np.pi * t / duration)
        tone = np.sin(freq * 2 * np.pi * t) * envelope * 0.4
        audio_int16 = (tone * 32767).astype(np.int16)

        wav_io = io.BytesIO()
        with wave.open(wav_io, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_int16.tobytes())
        wav_io.seek(0)
        return wav_io.read()

    async def play_beep(self) -> None:
        """Play a brief acknowledgement tone on wake word detection."""
        try:
            self._init_mixer()
            beep_bytes = self.generate_beep_wav()
            beep_io = io.BytesIO(beep_bytes)
            sound = pygame.mixer.Sound(beep_io)
            sound.play()
            await asyncio.sleep(0.18)
        except Exception as e:
            logger.warning(f"Could not play beep: {e}")

    def stop(self) -> None:
        """Immediately stop currently playing audio (barge-in)."""
        try:
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
                pygame.mixer.stop()
            self._is_playing = False
        except Exception as e:
            logger.warning(f"Error stopping playback: {e}")

    def is_playing(self) -> bool:
        return self._is_playing or (pygame.mixer.get_init() and pygame.mixer.music.get_busy())

    def _clean_text_for_speech(self, text: str) -> str:
        """Remove markdown syntax, URLs, and enforce no 'Aria' in responses."""
        if not text:
            return ""

        # Redact any passwords, OTPs, or sensitive numbers
        cleaned = self.safety.sanitize_for_tts(text)

        # Remove markdown bold/italics
        cleaned = re.sub(r"[*_`#]", "", cleaned)

        # Replace URLs with simple domain name
        cleaned = re.sub(r"https?://(?:www\.)?([a-zA-Z0-9.-]+)(?:/[^\s]*)?", r"\1", cleaned)

        # Enforce rule: never say 'Aria' in responses
        cleaned = re.sub(r"\bAria\b[,:]?\s*", "", cleaned, flags=re.IGNORECASE)

        return cleaned.strip()

    async def speak(self, text: str) -> None:
        """Synthesize text and play audio asynchronously through speakers."""
        clean_text = self._clean_text_for_speech(text)
        if not clean_text:
            return

        self.last_spoken_text = clean_text
        self.stop()
        self._is_playing = True

        tmp_path = None
        try:
            # Generate speech file using edge-tts
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp_path = tmp.name

            communicate = edge_tts.Communicate(
                text=clean_text,
                voice=self.settings.TTS_VOICE,
                rate="+10%"
            )
            await communicate.save(tmp_path)

            # Play via pygame mixer
            self._init_mixer()
            pygame.mixer.music.load(tmp_path)
            pygame.mixer.music.play()

            # Wait until finished or stopped
            while pygame.mixer.music.get_busy() and self._is_playing:
                await asyncio.sleep(0.05)

        except Exception as e:
            logger.error(f"TTS playback error: {e}")
        finally:
            self._is_playing = False
            if tmp_path and os.path.exists(tmp_path):
                try:
                    pygame.mixer.music.unload()
                    os.unlink(tmp_path)
                except Exception:
                    pass

    async def repeat_last(self) -> None:
        """Replay the most recent spoken response."""
        if self.last_spoken_text:
            await self.speak(self.last_spoken_text)
        else:
            await self.speak("No recent response to repeat.")


_tts_instance: Optional[EdgeTTSPlayer] = None


def get_tts() -> EdgeTTSPlayer:
    global _tts_instance
    if _tts_instance is None:
        _tts_instance = EdgeTTSPlayer()
    return _tts_instance
