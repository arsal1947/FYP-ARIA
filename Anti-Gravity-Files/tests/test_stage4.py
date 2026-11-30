"""Automated verification script for Stage 4: Voice layer (Wake word, STT, TTS, Keywords)."""

import asyncio
import os
import sys
import wave
import io
import numpy as np

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import get_settings
from voice.listener import get_listener
from voice.tts import get_tts
from voice.stt import get_stt
from voice.voice_controller import get_voice_controller


async def test_stage4():
    print("=" * 60)
    print("STAGE 4 VERIFICATION: Voice Layer (Wake Word, STT, TTS, Keywords)")
    print("=" * 60)

    listener = get_listener()
    tts = get_tts()
    stt = get_stt()
    controller = get_voice_controller()

    # --- 1. Wake Word & Variant Detection ---
    print("\n--- Test 1: Wake Word & Combined Utterance Parsing ---")

    # Primary wake word with embedded command
    detected, cmd = listener.extract_wake_and_command("Aria, open YouTube")
    print(f"'Aria, open YouTube' -> detected={detected}, cmd='{cmd}'")
    assert detected and cmd == "open YouTube", "Failed to extract command from 'Aria, open YouTube'"

    # Wake word variant: "area"
    detected, cmd = listener.extract_wake_and_command("area, search for python tutorials")
    print(f"'area, search for python tutorials' -> detected={detected}, cmd='{cmd}'")
    assert detected and cmd == "search for python tutorials", "Failed variant 'area'"

    # Wake word variant: "arya"
    detected, cmd = listener.extract_wake_and_command("arya, close tab")
    print(f"'arya, close tab' -> detected={detected}, cmd='{cmd}'")
    assert detected and cmd == "close tab", "Failed variant 'arya'"

    # Standalone wake word
    detected, cmd = listener.extract_wake_and_command("Aria")
    print(f"'Aria' -> detected={detected}, cmd='{cmd}'")
    assert detected and cmd is None, "Failed standalone wake word"

    # Negative test (no wake word)
    detected, cmd = listener.extract_wake_and_command("Hello there computer")
    print(f"'Hello there computer' -> detected={detected}")
    assert not detected, "Should not detect wake word in generic sentence"

    print("[PASS] Wake word and variants verified.")

    # --- 2. Control Keywords Handling ---
    print("\n--- Test 2: Voice Control Keywords ---")

    # Keyword: "browser off"
    handled = await controller.check_control_keywords("browser off")
    assert handled and not controller.is_enabled, "Failed to disable browser"
    print("[PASS] 'browser off' disabled agent.")

    # Keyword: "browser on"
    handled = await controller.check_control_keywords("browser on")
    assert handled and controller.is_enabled, "Failed to enable browser"
    print("[PASS] 'browser on' re-enabled agent.")

    # Keyword: "stop"
    handled = await controller.check_control_keywords("stop")
    assert handled, "Failed to handle 'stop'"
    print("[PASS] 'stop' handled.")

    # Keyword: "repeat"
    tts.last_spoken_text = "Navigated to Example Domain."
    handled = await controller.check_control_keywords("repeat")
    assert handled, "Failed to handle 'repeat'"
    print("[PASS] 'repeat' handled.")

    # --- 3. TTS Text Sanitization & Cleaning ---
    print("\n--- Test 3: TTS Text Sanitization & 'Aria' Exclusion ---")

    # Rule: Never say 'Aria' in responses
    raw_response = "Aria: Navigated to YouTube successfully."
    cleaned = tts._clean_text_for_speech(raw_response)
    print(f"Raw: '{raw_response}' -> Cleaned: '{cleaned}'")
    assert "aria" not in cleaned.lower(), "Response must not say 'Aria'"

    # Rule: Redact sensitive passwords/OTPs from spoken text
    raw_sensitive = "Your password is secret123 and OTP is 987654"
    cleaned_sensitive = tts._clean_text_for_speech(raw_sensitive)
    print(f"Raw: '{raw_sensitive}' -> Cleaned: '{cleaned_sensitive}'")
    assert "987654" not in cleaned_sensitive, "OTP must be redacted"

    # Rule: Remove markdown artifacts
    raw_md = "Opened **Google** with `status 200`."
    cleaned_md = tts._clean_text_for_speech(raw_md)
    print(f"Raw: '{raw_md}' -> Cleaned: '{cleaned_md}'")
    assert "**" not in cleaned_md and "`" not in cleaned_md, "Markdown characters must be stripped"

    print("[PASS] TTS speech text sanitization verified.")

    # --- 4. Audio Beep Generation ---
    print("\n--- Test 4: Acknowledgement Beep Generation ---")
    beep_wav = tts.generate_beep_wav(freq=880.0, duration=0.15)
    assert len(beep_wav) > 100, "Beep WAV bytes empty"

    # Validate WAV header
    with wave.open(io.BytesIO(beep_wav), "rb") as wf:
        assert wf.getnchannels() == 1, "Expected mono"
        assert wf.getsampwidth() == 2, "Expected 16-bit"
        assert wf.getframerate() == 24000, "Expected 24kHz"
    print(f"[PASS] Beep WAV generated successfully ({len(beep_wav)} bytes, valid WAV format).")

    # --- 5. STT Audio Format Conversion ---
    print("\n--- Test 5: STT Audio to WAV Conversion ---")
    mock_audio = np.zeros(16000, dtype=np.float32)  # 1 second of silence
    wav_out = stt.audio_to_wav_bytes(mock_audio, sample_rate=16000)
    assert len(wav_out) > 32000, "Expected at least 32kB for 1s of 16-bit 16kHz audio"
    with wave.open(io.BytesIO(wav_out), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
    print("[PASS] Audio to WAV bytes conversion verified.")

    print("\n" + "=" * 60)
    print("ALL STAGE 4 CHECKS PASSED SUCCESSFULLY!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_stage4())
