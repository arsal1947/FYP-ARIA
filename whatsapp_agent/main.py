"""
ARIA — WhatsApp Agent
Flow: connect → choose Text or Voice → ask recipient → ask message → confirm → send
Run: python main.py
"""

import logging
import os
import time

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

INPUT_MODE = "text"  # set by choose_mode(): "text" or "voice"


# ── Mode helpers ─────────────────────────────────────────────
def choose_mode():
    """Ask the user whether they want text or voice."""
    global INPUT_MODE
    print("\n" + "=" * 50)
    print("   How would you like to use ARIA?")
    print("   1. Text  (you type, ARIA prints)")
    print("   2. Voice (you speak, ARIA speaks)")
    print("=" * 50)
    while True:
        choice = input("Enter 1 or 2: ").strip().lower()
        if choice in ("1", "text", "t"):
            INPUT_MODE = "text"
            break
        if choice in ("2", "voice", "v"):
            INPUT_MODE = "voice"
            break
        print("Please enter 1 for Text or 2 for Voice.")
    say(f"{INPUT_MODE.capitalize()} mode selected.")


def say(text: str):
    """Speak in voice mode, print in text mode."""
    if INPUT_MODE == "voice":
        speak(text)
    else:
        print(f"[ARIA]: {text}")


def hear(typed_prompt: str) -> str:
    """Voice mode: listen, fall back to typing. Text mode: just type."""
    if INPUT_MODE == "voice":
        result = listen()
        if result and result.strip():
            return result.strip()
    return input(typed_prompt).strip()


def get_input(prompt: str) -> str:
    say(prompt)
    return hear("✏️  Type your answer: ")


# ── Send flow ────────────────────────────────────────────────
def run_send_flow(wa_client: WhatsAppAgentClient):
    # Step 1: Who?
    name_query = get_input("Who would you like to send a message to?")
    if not name_query:
        say("I didn't catch a name. Let's try again.")
        return

    # Step 2: Search
    say(f"Searching for {name_query}...")
    matches = search_contacts_by_name(wa_client.client, name_query)

    if not matches:
        say(f"I couldn't find anyone named {name_query} in your contacts or groups. Please try again.")
        return

    # Step 3: Pick if multiple
    if len(matches) == 1:
        selected = matches[0]
        kind = "group" if selected.is_group else "contact"
        say(f"Found {kind}: {selected.display_name}.")
    else:
        listing = ". ".join(
            f"{i+1}: {m.display_name}" + (" (group)" if m.is_group else "")
            for i, m in enumerate(matches)
        )
        say(f"I found {len(matches)} matches. {listing}. Which number do you want?")
        pick_raw = hear("✏️  Type the number: ")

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
            say("I didn't catch a valid number. Please try again.")
            return

        selected = matches[picked]
        say(f"Got it, {selected.display_name}.")

    # Step 4: What message?
    message = get_input(f"What message would you like to send to {selected.display_name}?")
    if not message:
        say("I didn't catch a message. Please try again.")
        return

    # Step 5: Confirm
    say(f"Ready to send to {selected.display_name}: {message}. Should I send it?")
    confirm = hear("✏️  yes / no: ").lower()

    if any(word in confirm.split() for word in ("yes", "sure", "yeah", "ok", "okay", "send", "yep")) \
            and "no" not in confirm.split():
        # Step 6: Send
        wa_client.send(selected.jid, message)
        say(f"Message sent to {selected.display_name}!")
    else:
        say("Message cancelled.")


def wait_for_connection(wa_client: WhatsAppAgentClient, timeout: int = 120):
    print("\n⏳ Waiting for WhatsApp connection...")
    print("   👉 If a QR code appears, scan it with your phone:")
    print("   WhatsApp → ⋮ → Linked Devices → Link a Device\n")
    start = time.time()
    while time.time() - start < timeout:
        if wa_client.client.is_connected:
            return True
        time.sleep(1)
    return False


def main():
    print("ARIA WhatsApp agent starting up...")

    wa_client = WhatsAppAgentClient(session_name="aria-whatsapp")
    wa_client.connect_in_background()
    time.sleep(5)

    if not wa_client.client.is_connected:
        if not wait_for_connection(wa_client, timeout=120):
            print("Could not connect to WhatsApp. Please restart and try again.")
            os._exit(1)

    print("\n✅ WhatsApp connected!")

    # Ask Text or Voice right after connecting
    choose_mode()

    say("I'm ready.")
    print("\n" + "=" * 50)
    print(f"   ARIA WhatsApp Agent — Ready ({INPUT_MODE} mode)")
    print("   Press Ctrl+C to exit")
    print("=" * 50 + "\n")

    while True:
        try:
            run_send_flow(wa_client)
            print()
            again = input("Send another message? (yes/no): ").strip().lower()
            if again not in ("yes", "y"):
                say("Goodbye!")
                os._exit(0)
        except KeyboardInterrupt:
            say("Shutting down.")
            os._exit(0)
        except Exception as e:
            logger.error(f"Error in send flow: {e}")
            say("Something went wrong. Let's try again.")


if __name__ == "__main__":
    main()
    