"""
Self-contained voice I/O for the WhatsApp agent module.
STT: Groq Whisper
TTS: edge-tts (free, no API key, Microsoft neural voices)

This module owns its own mic capture loop so the WhatsApp agent can run
standalone without depending on ARIA's main voice pipeline.
"""

import io
import logging
import os
import tempfile
import wave
from dotenv import load_dotenv
import numpy as np
import sounddevice as sd
from groq import Groq

logger = logging.getLogger("aria.whatsapp.voice")

import os
from dotenv import load_dotenv
load_dotenv()
_groq = Groq(api_key=os.getenv("GROQ_API_KEY"))
SAMPLE_RATE = 16000
CHANNELS = 1
SILENCE_THRESHOLD = 500      # energy threshold for VAD, tune to your mic
SILENCE_DURATION_SEC = 1.2   # stop recording after this much silence
MAX_RECORD_SEC = 30

TTS_VOICE = "en-US-GuyNeural"  # swap for any edge-tts voice you prefer


def speak(text: str) -> None:
    """
    Convert text to speech via edge-tts and play it back.
    Falls back to printing if TTS or playback fails for any reason,
    so a network hiccup never kills the agent loop.
    """
    logger.info(f"[TTS] {text}")
    try:
        import asyncio
        import edge_tts
        import pygame

        async def _synthesize(path: str):
            communicate = edge_tts.Communicate(text, voice=TTS_VOICE)
            await communicate.save(path)

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp_path = tmp.name

        asyncio.run(_synthesize(tmp_path))

        pygame.mixer.init()
        pygame.mixer.music.load(tmp_path)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.Clock().tick(10)
        pygame.mixer.music.unload()  # release the file handle explicitly before deleting
        pygame.mixer.quit()

        try:
            os.remove(tmp_path)
        except PermissionError:
            # Windows can briefly hold the file lock even after unload/quit;
            # not worth failing the whole speak() call over a leftover temp file
            logger.warning(f"Could not delete temp audio file (non-fatal): {tmp_path}")
    except Exception as e:
        # Never let a TTS failure kill the agent loop -- fall back to console
        logger.error(f"TTS failed, falling back to printed text: {e}")
        print(f"[ARIA]: {text}")


def _record_until_silence(max_record_sec: float = MAX_RECORD_SEC) -> np.ndarray:
    """
    Records from the default mic until a period of silence is detected
    (simple energy-based VAD), or max_record_sec is hit.
    """
    frames = []
    silence_chunks = 0
    chunk_dur = 0.2
    chunk_size = int(SAMPLE_RATE * chunk_dur)
    max_chunks = int(max_record_sec / chunk_dur)
    silence_chunks_needed = int(SILENCE_DURATION_SEC / chunk_dur)

    started_talking = False

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16") as stream:
        for _ in range(max_chunks):
            chunk, _ = stream.read(chunk_size)
            frames.append(chunk)
            energy = np.abs(chunk).mean()

            if energy > SILENCE_THRESHOLD:
                started_talking = True
                silence_chunks = 0
            elif started_talking:
                silence_chunks += 1
                if silence_chunks >= silence_chunks_needed:
                    break

    return np.concatenate(frames, axis=0)


def _to_wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)  # int16
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())
    return buf.getvalue()


def listen(max_record_sec: float = MAX_RECORD_SEC) -> str:
    """
    Records mic input until silence, transcribes via Groq Whisper, returns text.
    Returns "" on failure or empty input so callers can re-prompt.

    max_record_sec: caps how long a single recording can block for. The
    default (30s) suits normal flow conversation turns; callers doing
    lightweight/background listening (e.g. a wake-phrase loop) should pass
    something shorter so a stuck Ctrl+C wait can't drag on as long.
    """
    logger.info("Listening...")
    audio = _record_until_silence(max_record_sec)

    if audio.size == 0 or np.abs(audio).mean() < SILENCE_THRESHOLD * 0.5:
        return ""

    wav_bytes = _to_wav_bytes(audio)

    try:
        # Send bytes directly to Groq -- no need to round-trip through a
        # temp file at all here, which sidesteps Windows file-locking
        # issues entirely (NamedTemporaryFile stays open-for-write on
        # Windows, so re-opening it in the same block raises Permission
        # denied there, unlike on Linux/Mac).
        transcript = _groq.audio.transcriptions.create(
            file=("audio.wav", wav_bytes),
            model="whisper-large-v3",
        )
        text = transcript.text.strip()
        logger.info(f"[STT] {text}")
        return text
    except Exception as e:
        logger.error(f"STT failed: {e}")
        return ""


def listen_for_message_or_file() -> str:
    """
    For the 'compose message' step: user can either speak the message
    or write it into a txt file. Checks for a drop-in file first,
    falls back to voice.
    """
    import os

    DROP_FILE = "message_to_send.txt"
    if os.path.exists(DROP_FILE):
        with open(DROP_FILE, "r", encoding="utf-8") as f:
            content = f.read().strip()
        os.remove(DROP_FILE)  # consume it so it's not reused next time
        if content:
            logger.info(f"[TXT INPUT] {content}")
            return content

    return listen()