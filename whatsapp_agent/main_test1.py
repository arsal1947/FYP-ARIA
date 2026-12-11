"""
ARIA — WhatsApp Agent
Simple flow: connect → ask recipient → ask message → confirm → send
Run: python main.py
First run: scan QR code in terminal. Session saved automatically after that.
"""

import logging
import os
import time
import threading

from dotenv import load_dotenv
load_dotenv()

from voice_io import speak, listen
from whatsapp_client import WhatsAppAgentClient
from contact_search import search_contacts_by_name

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("aria.whatsapp.main")


def get_input(prompt: str) -> str:
    """Speak the prompt, then listen for voice OR fallback to typed input."""
    speak(prompt)
    result = listen()
    if not result or not result.strip():
        # Voice failed or was silent — fall back to keyboard
        result = input("✏️  Type your answer: ").strip()
    return result


def run_send_flow(wa_client: WhatsAppAgentClient):
    """
    One complete send cycle:
    1. Ask who to send to
    2. Search contacts
    3. If multiple matches → let user pick
    4. Ask what message to send
    5. Confirm
    6. Send
    """
    # ── Step 1: Who? ─────────────────────────────────────────
    name_query = get_input("Who would you like to send a message to?")
    if not name_query:
        speak("I didn't catch a name. Let's try again.")
        return

    # ── Step 2: Search ───────────────────────────────────────
    speak(f"Searching for {name_query}...")
    matches = search_contacts_by_name(wa_client.client, name_query)

    if not matches:
        speak(f"I couldn't find anyone named {name_query} in your contacts or groups. Please try again.")
        return

    # ── Step 3: Pick if multiple ─────────────────────────────
    if len(matches) == 1:
        selected = matches[0]
        kind = "group" if selected.is_group else "contact"
        speak(f"Found {kind}: {selected.display_name}.")
    else:
        listing = ". ".join(
            f"{i+1}: {m.display_name}" + (" (group)" if m.is_group else "")
            for i, m in enumerate(matches)
        )
        speak(f"I found {len(matches)} matches. {listing}. Which number do you want?")
        pick_raw = listen()
        if not pick_raw:
            pick_raw = input("✏️  Type the number: ").strip()

        # Parse number (handles both "2" and "two")
        picked = None
        for token in pick_raw.split():
            if token.strip(".,").isdigit():
                picked = int(token.strip(".,")) - 1
                break
        if picked is None:
            try:
                from word2number import w2n
                picked = w2n.word_to_num(pick_raw.strip().lower()) - 1
            except Exception:
                pass

        if picked is None or not (0 <= picked < len(matches)):
            speak("I didn't catch a valid number. Please try again.")
            return

        selected = matches[picked]
        speak(f"Got it, {selected.display_name}.")

    # ── Step 4: What message? ─────────────────────────────────
    message = get_input(f"What message would you like to send to {selected.display_name}?")
    if not message or not message.strip():
        speak("I didn't catch a message. Please try again.")
        return

    # ── Step 5: Confirm ───────────────────────────────────────
    speak(f"Ready to send to {selected.display_name}: {message}. Should I send it?")
    confirm = listen()
    if not confirm:
        confirm = input("✏️  yes / no: ").strip()

    if any(word in (confirm or "").lower() for word in ("yes", "sure", "go ahead", "send", "yeah", "ok")):
        # ── Step 6: Send ─────────────────────────────────────
        wa_client.send(selected.jid, message)
        speak(f"Message sent to {selected.display_name}!")
    else:
        speak("Message cancelled.")


def wait_for_connection(wa_client: WhatsAppAgentClient, timeout: int = 120):
    """Wait until WhatsApp is connected or timeout."""
    print("\n⏳ Waiting for WhatsApp connection...")
    print("   👉 Scan the QR code above with your phone:")
    print("   WhatsApp → ⋮ → Linked Devices → Link a Device\n")
    start = time.time()
    while time.time() - start < timeout:
        if wa_client.client.is_connected:
            return True
        time.sleep(1)
    return False


def main():
    speak("WhatsApp agent starting up.")

    wa_client = WhatsAppAgentClient(session_name="aria-whatsapp")
    wa_client.connect_in_background()

    # Give neonize time to either load saved session or show QR
    time.sleep(5)

    if not wa_client.client.is_connected:
        connected = wait_for_connection(wa_client, timeout=120)
        if not connected:
            speak("Could not connect to WhatsApp. Please restart and try scanning the QR code again.")
            return

    speak("WhatsApp connected! I'm ready.")
    print("\n" + "="*50)
    print("   ARIA WhatsApp Agent — Ready")
    print("   Press Ctrl+C to exit")
    print("="*50 + "\n")

    while True:
        try:
            run_send_flow(wa_client)
            print()
            again = input("Send another message? (yes/no): ").strip().lower()
            if again not in ("yes", "y"):
                speak("Goodbye!")
                break
        except KeyboardInterrupt:
            speak("Shutting down.")
            break
        except Exception as e:
            logger.error(f"Error in send flow: {e}")
            speak("Something went wrong. Let's try again.")


if __name__ == "__main__":
    main()
