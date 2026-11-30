"""ARIA Browser Automation Agent — Main Entry Point."""

import argparse
import asyncio
import os
import sys

from config.settings import get_settings
from core.agent import handle_command
from core.browser import get_chrome_manager


async def run_first_run_setup():
    """First-run interactive setup for logging into personal accounts."""
    settings = get_settings()
    manager = get_chrome_manager()

    print("=" * 65)
    print("  ARIA BROWSER AUTOMATION — INITIAL PROFILE SETUP")
    print("=" * 65)
    print(f"Dedicated Automation Profile: {settings.get_automation_dir()}")
    print("Your normal Chrome profile (Profile 1) is completely untouched.\n")
    print("Launching Chrome in automation mode...")

    await manager.connect()

    print("\n[+] Chrome is now open with your dedicated ARIA Automation profile.")
    print("[*] Please log into your Google, GitHub, YouTube, or other accounts now.")
    print("[*] Because of Windows App-Bound Encryption, your logins will persist permanently")
    print("    inside this profile across all future ARIA sessions.\n")

    input("Press [Enter] here once you have finished logging into your accounts... ")
    print("\n[+] Profile setup complete! You can now start issuing commands.")


async def text_repl():
    """Interactive command-line mode to test browser commands without audio/mic."""
    settings = get_settings()
    manager = get_chrome_manager()

    # Check if first run
    automation_dir = settings.get_automation_dir()
    if not os.path.exists(automation_dir) or not os.listdir(automation_dir):
        print(f"[*] First run detected for profile at {automation_dir}.")
        await run_first_run_setup()

    print("=" * 65)
    print("  ARIA Browser Automation Agent — Text Input Mode")
    print("=" * 65)
    print("Type your browser commands in plain English.")
    print("Examples:")
    print("  - open youtube")
    print("  - search for LangGraph tutorials")
    print("  - scroll down")
    print("  - new tab")
    print("  - list tabs")
    print("  - switch to tab 1")
    print("  - read title")
    print("  - type 'hello world' into search")
    print("  - take screenshot")
    print("  - close tab")
    print("Type 'exit' or 'quit' to stop.\n")

    # Connect to Chrome on startup
    print("Connecting to Chrome...")
    try:
        await manager.connect()
        print(f"[+] Connected to Chrome CDP on port {settings.CDP_PORT}.\n")
    except Exception as e:
        print(f"[-] Could not connect to Chrome: {e}")
        print("Please check your Chrome path in .env or make sure Chrome is installed.\n")

    while True:
        try:
            user_input = input("You > ").strip()
            if not user_input:
                continue

            if user_input.lower() in ("exit", "quit", "q"):
                print("Exiting ARIA Browser Agent. Goodbye!")
                break

            print("[*] Processing command...")
            result = await handle_command(user_input)

            # Display response
            print(f"ARIA > {result.message}")
            if result.needs_clarification:
                print(f"       [Clarification Needed]: {result.clarification_question}")
            if result.data:
                print(f"       [Data]: {result.data}")
            print()

        except (KeyboardInterrupt, EOFError):
            print("\nExiting ARIA Browser Agent. Goodbye!")
            break
        except Exception as e:
            print(f"[-] Error: {e}\n")

    await manager.disconnect()


def main():
    parser = argparse.ArgumentParser(description="ARIA Browser Automation Agent")
    parser.add_argument(
        "--mode",
        choices=["text", "voice", "setup"],
        default="text",
        help="Operating mode: 'text' (terminal REPL), 'voice' (microphone loop), 'setup' (login setup)",
    )
    args = parser.parse_args()

    if args.mode == "setup":
        asyncio.run(run_first_run_setup())
    elif args.mode == "voice":
        from voice.voice_controller import get_voice_controller
        asyncio.run(get_voice_controller().run())
    else:
        asyncio.run(text_repl())


if __name__ == "__main__":
    main()
