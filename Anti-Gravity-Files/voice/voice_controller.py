"""Voice controller orchestrating continuous wake word listening, STT, command execution, and TTS."""

import asyncio
import logging
from typing import Optional

from config.settings import get_settings
from core.agent import handle_command
from core.browser import get_chrome_manager
from core.action_executor import ActionExecutor
from voice.listener import VoiceListener, get_listener
from voice.stt import GroqSTT, get_stt
from voice.tts import EdgeTTSPlayer, get_tts

logger = logging.getLogger(__name__)


class VoiceController:
    """Orchestrates the continuous voice loop for ARIA Browser Automation."""

    def __init__(self):
        self.settings = get_settings()
        self.listener: VoiceListener = get_listener()
        self.tts: EdgeTTSPlayer = get_tts()
        self.stt: GroqSTT = get_stt()
        self.executor: ActionExecutor = ActionExecutor()
        self.chrome_manager = get_chrome_manager()
        self.is_enabled: bool = True
        self.is_running: bool = False

    async def check_control_keywords(self, text: str) -> bool:
        """
        Handle top-level voice control keywords.
        Returns True if a keyword was handled.
        """
        clean = text.strip().lower()

        # 1. Browser enable / disable
        if clean in ("browser off", "turn browser off", "disable browser"):
            self.is_enabled = False
            await self.tts.speak("Browser control disabled.")
            return True

        if clean in ("browser on", "turn browser on", "enable browser"):
            self.is_enabled = True
            await self.tts.speak("Browser control enabled.")
            return True

        # 2. Stop / Cancel / Barge-in
        if clean in ("stop", "cancel", "halt", "shut up", "pause"):
            self.tts.stop()
            await self.tts.speak("Stopped.")
            return True

        # 3. Undo
        if clean in ("undo", "revert", "undo that"):
            success, msg = await self.executor.undo_last_action()
            await self.tts.speak(msg)
            return True

        # 4. Repeat
        if clean in ("repeat", "repeat that", "say that again", "what did you say"):
            await self.tts.repeat_last()
            return True

        return False

    async def process_voice_command(self, command_text: str) -> None:
        """Execute command and speak response, with multi-turn clarification if needed."""
        if not command_text:
            return

        # Check for keywords first
        if await self.check_control_keywords(command_text):
            return

        if not self.is_enabled:
            logger.info("Command received but browser agent is currently disabled.")
            return

        # Execute through core handle_command
        result = await handle_command(command_text)

        # Multi-turn clarification loop
        if result.needs_clarification and result.clarification_question:
            await self.tts.speak(result.clarification_question)
            await self.tts.play_beep()

            # Listen for user's voice reply
            reply_text = await self.listener.listen_for_command(timeout=8.0)
            if reply_text:
                followup_result = await handle_command(reply_text)
                await self.tts.speak(followup_result.message)
            else:
                await self.tts.speak("Action cancelled due to no response.")
            return

        # Speak result
        await self.tts.speak(result.message)

    async def run(self) -> None:
        """Main continuous listening loop."""
        self.is_running = True
        logger.info("Starting ARIA Voice Loop...")
        print("=" * 60)
        print(f"  ARIA Voice Controller Active — Wake word: '{self.settings.WAKE_WORD}'")
        print("  Keywords: 'browser on', 'browser off', 'stop', 'undo', 'repeat'")
        print("  Press Ctrl+C in terminal to exit.")
        print("=" * 60 + "\n")

        # Connect to Chrome on voice start
        await self.chrome_manager.connect()

        while self.is_running:
            try:
                # 1. Listen for audio phrase
                wav_bytes = await self.listener.record_phrase(max_duration=6.0, silence_timeout=1.0)
                if not wav_bytes:
                    await asyncio.sleep(0.1)
                    continue

                # 2. Transcribe
                transcript = await self.stt.transcribe(wav_bytes)
                if not transcript:
                    continue

                clean_text = transcript.strip()
                logger.info(f"Heard audio transcript: '{clean_text}'")

                # 3. Check for direct keywords even without wake word (e.g. "stop")
                if clean_text.lower() in ("stop", "cancel"):
                    self.tts.stop()
                    continue

                # 4. Check for wake word
                has_wake, embedded_command = self.listener.extract_wake_and_command(clean_text)

                if has_wake:
                    # Acknowledge detection
                    await self.tts.play_beep()

                    if embedded_command:
                        # Case: "Aria, open YouTube"
                        print(f"User > {clean_text}")
                        await self.process_voice_command(embedded_command)
                    else:
                        # Case: Just "Aria" -> wait for subsequent command
                        print("User > [Wake word heard, listening for command...]")
                        command_text = await self.listener.listen_for_command(timeout=10.0)
                        if command_text:
                            print(f"User > {command_text}")
                            await self.process_voice_command(command_text)
                        else:
                            await self.tts.speak("I didn't hear a command.")

            except (KeyboardInterrupt, asyncio.CancelledError):
                break
            except Exception as e:
                logger.error(f"Voice loop iteration error: {e}")
                await asyncio.sleep(0.5)

        self.is_running = False
        print("\nARIA Voice Controller stopped.")

    def stop(self) -> None:
        self.is_running = False
        self.tts.stop()


_controller_instance: Optional[VoiceController] = None


def get_voice_controller() -> VoiceController:
    global _controller_instance
    if _controller_instance is None:
        _controller_instance = VoiceController()
    return _controller_instance
