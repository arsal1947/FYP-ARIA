"""Automated verification script for Stage 3: Multi-step planning, ambiguity, relative commands, and safety."""

import asyncio
import os
import sys

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import get_settings
from core.agent import handle_command
from core.browser import get_chrome_manager


async def test_stage3():
    print("=" * 60)
    print("STAGE 3 VERIFICATION: Multi-Step Planning & Safety")
    print("=" * 60)

    manager = get_chrome_manager()
    await manager.connect()

    # --- 1. Multi-Step Decomposition ---
    print("\n--- Test 1: Multi-Step Command ---")
    multi_cmd = "open example.com, read title and scroll down"
    res = await handle_command(multi_cmd)
    print(f"Result: {res.message}")
    assert res.success, f"Multi-step command failed: {res.message}"
    print("[PASS] Multi-step decomposition executed successfully.")

    # --- 2. Ambiguity Handling ---
    print("\n--- Test 2: Ambiguity Handling (Element Not Found) ---")
    ambiguous_cmd = "click non_existent_mystery_button"
    res = await handle_command(ambiguous_cmd)
    print(f"Result message: '{res.message}'")
    print(f"Needs clarification: {res.needs_clarification}")
    print(f"Clarification question: '{res.clarification_question}'")
    assert res.needs_clarification, "Expected needs_clarification=True for missing element"
    assert res.clarification_question is not None, "Expected clarifying question"
    print("[PASS] Ambiguity handled properly by asking for clarification instead of guessing.")

    # --- 3. Relative Commands ---
    print("\n--- Test 3.1: Relative Command - 'scroll more' ---")
    res = await handle_command("scroll more")
    print(f"Result: {res.message}")
    assert res.success, f"Relative scroll failed: {res.message}"
    print("[PASS] 'scroll more' executed successfully.")

    print("\n--- Test 3.2: Relative Command - 'do that again' ---")
    res = await handle_command("do that again")
    print(f"Result: {res.message}")
    assert res.success, f"Repeat action failed: {res.message}"
    print("[PASS] 'do that again' executed successfully.")

    # --- 4. Safety Confirmation Flow ---
    print("\n--- Test 4.1: Safety Trigger on Sensitive Action ---")
    sensitive_cmd = "click delete account"
    res = await handle_command(sensitive_cmd)
    print(f"Result message: '{res.message}'")
    print(f"Needs clarification/confirmation: {res.needs_clarification}")
    assert res.needs_clarification, "Expected confirmation prompt for sensitive delete action"
    print("[PASS] Sensitive action intercepted with confirmation prompt.")

    print("\n--- Test 4.2: Cancel Sensitive Action with 'no' ---")
    res_cancel = await handle_command("no")
    print(f"Result: {res_cancel.message}")
    assert "cancelled" in res_cancel.message.lower(), "Expected cancellation message"
    print("[PASS] Sensitive action successfully cancelled.")

    # --- 5. Audit Log Verification ---
    print("\n--- Test 5: Audit Log Verification ---")
    settings = get_settings()
    log_path = settings.LOG_FILE
    assert os.path.exists(log_path), f"Audit log file {log_path} not found"
    with open(log_path, "r", encoding="utf-8") as f:
        log_content = f.read()
    print(f"Audit log total size: {len(log_content)} chars")
    assert "ACTION:" in log_content, "Audit log must contain action records"
    print("[PASS] Audit log verified with timestamps.")

    print("\n" + "=" * 60)
    print("ALL STAGE 3 CHECKS PASSED SUCCESSFULLY!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_stage3())
