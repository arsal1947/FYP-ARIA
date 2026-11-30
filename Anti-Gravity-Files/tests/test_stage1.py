"""Automated verification script for Stage 1: Chrome connection & basic navigation."""

import asyncio
import os
import sys

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import get_settings
from core.agent import handle_command
from core.browser import get_chrome_manager


async def test_stage1():
    print("=" * 60)
    print("STAGE 1 VERIFICATION: Chrome Connection & Basic Navigation")
    print("=" * 60)

    settings = get_settings()
    chrome_path = settings.get_chrome_path()
    automation_dir = settings.get_automation_dir()

    print(f"[*] Chrome Path: {chrome_path}")
    print(f"[*] Automation Profile: {automation_dir}")
    print(f"[*] CDP URL: {settings.cdp_url}")

    # Verify that Profile 1 is NOT targeted
    normal_profile = r"C:\Users\Arsal Riaz\AppData\Local\Google\Chrome\User Data\Profile 1"
    assert automation_dir.lower() != normal_profile.lower(), "CRITICAL: Automation profile must not touch Profile 1!"
    print("[PASS] Automation profile is isolated from Profile 1.")

    # 1. Connect and navigate to example.com
    print("\n--- Test 1: Navigation ---")
    res = await handle_command("open example.com")
    print(f"Result: success={res.success} | message='{res.message}'")
    assert res.success, f"Navigation failed: {res.message}"
    print("[PASS] Navigation succeeded.")

    # 2. Read title
    print("\n--- Test 2: Read Title ---")
    res = await handle_command("read title")
    print(f"Result: success={res.success} | message='{res.message}' | data={res.data}")
    assert res.success, f"Read title failed: {res.message}"
    assert "Example Domain" in res.message or (res.data and "Example Domain" in res.data.get("title", "")), "Title did not match"
    print("[PASS] Read title verified: Example Domain")

    # 3. Search web
    print("\n--- Test 3: Search Web ---")
    res = await handle_command("search for playwright python")
    print(f"Result: success={res.success} | message='{res.message}'")
    assert res.success, f"Search failed: {res.message}"
    print("[PASS] Search executed successfully.")

    # 4. History: Go Back
    print("\n--- Test 4: Go Back ---")
    res = await handle_command("go back")
    print(f"Result: success={res.success} | message='{res.message}'")
    assert res.success, f"Go back failed: {res.message}"
    print("[PASS] Go back succeeded.")

    # 5. Reload
    print("\n--- Test 5: Reload ---")
    res = await handle_command("reload")
    print(f"Result: success={res.success} | message='{res.message}'")
    assert res.success, f"Reload failed: {res.message}"
    print("[PASS] Reload succeeded.")

    # 6. List tabs
    print("\n--- Test 6: List Tabs ---")
    res = await handle_command("list tabs")
    print(f"Result: success={res.success} | message='{res.message}' | data={res.data}")
    assert res.success, f"List tabs failed: {res.message}"
    print("[PASS] List tabs succeeded.")

    print("\n" + "=" * 60)
    print("ALL STAGE 1 CHECKS PASSED SUCCESSFULLY!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_stage1())
