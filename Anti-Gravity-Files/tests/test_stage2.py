"""Automated verification script for Stage 2: Tabs, clicking, and typing."""

import asyncio
import os
import sys

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import get_settings
from core.agent import handle_command
from core.browser import get_chrome_manager


async def test_stage2():
    print("=" * 60)
    print("STAGE 2 VERIFICATION: Tabs, Clicking, and Typing")
    print("=" * 60)

    manager = get_chrome_manager()
    await manager.connect()

    # --- 1. Tab Management ---
    print("\n--- Test 1.1: Open New Tab ---")
    res = await handle_command("new tab")
    print(f"Result: {res.message}")
    assert res.success, "Failed to open new tab"

    print("\n--- Test 1.2: Navigate in Tab ---")
    res = await handle_command("open example.com")
    print(f"Result: {res.message}")
    assert res.success, "Failed to navigate"

    print("\n--- Test 1.3: List Tabs ---")
    res = await handle_command("list tabs")
    print(f"Result: {res.message}")
    assert res.success, "Failed to list tabs"
    tabs_count = len(res.data.get("tabs", [])) if res.data else 0
    print(f"Total open tabs: {tabs_count}")
    assert tabs_count >= 2, f"Expected at least 2 tabs, found {tabs_count}"

    print("\n--- Test 1.4: Switch to Tab by Index ---")
    res = await handle_command("switch to tab 1")
    print(f"Result: {res.message}")
    assert res.success, "Failed to switch tab by index"

    print("\n--- Test 1.6: Switch to Tab by Name ---")
    res = await handle_command("go to the Example Domain tab")
    print(f"Result: {res.message}")
    assert res.success, "Failed to switch tab by name"

    # --- 2. Clicking ---
    print("\n--- Test 2.1: Click link by visible text on example.com ---")
    res = await handle_command("click Learn more")
    print(f"Result: {res.message}")
    assert res.success, "Failed to click link"

    res_title = await handle_command("read title")
    print(f"Page title after click: {res_title.message}")

    # --- 3. Typing and Keyboard ---
    print("\n--- Test 3.1: Navigate to Google ---")
    res = await handle_command("open google.com")
    print(f"Result: {res.message}")
    assert res.success, "Failed to navigate to Google"

    print("\n--- Test 3.2: Type search term ---")
    res = await handle_command("type 'LangGraph Agent' into search")
    print(f"Result: {res.message}")
    assert res.success, "Failed to type into search"

    print("\n--- Test 3.3: Press Enter key ---")
    res = await handle_command("press Enter")
    print(f"Result: {res.message}")
    assert res.success, "Failed to press Enter"

    await asyncio.sleep(2)
    res_title = await handle_command("read title")
    print(f"Title after search: {res_title.message}")

    # --- 4. Close Tab ---
    print("\n--- Test 4.1: Close Tab ---")
    res = await handle_command("close tab")
    print(f"Result: {res.message}")
    assert res.success, "Failed to close tab"

    print("\n" + "=" * 60)
    print("ALL STAGE 2 CHECKS PASSED SUCCESSFULLY!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_stage2())
