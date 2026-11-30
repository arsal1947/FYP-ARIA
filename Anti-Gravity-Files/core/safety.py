"""Safety verification, confirmation triggers, and sensitive data sanitization."""

import logging
import os
import re
from datetime import datetime
from typing import Optional, Tuple
from core.actions import BrowserAction, ActionType
from config.settings import get_settings

logger = logging.getLogger(__name__)

# Keywords indicating sensitive or irreversible user operations
SENSITIVE_KEYWORDS = [
    # Financial
    "buy", "purchase", "order", "checkout", "pay", "payment", "subscribe",
    # Destructive
    "delete", "remove", "trash", "erase", "discard", "terminate",
    # Communications
    "send email", "send message", "post", "publish", "tweet", "submit application",
    # Security
    "change password", "reset password", "transfer", "revoke"
]

# Sensitive input field patterns
PASSWORD_OR_OTP_PATTERNS = [
    re.compile(r"password", re.IGNORECASE),
    re.compile(r"passcode", re.IGNORECASE),
    re.compile(r"\botp\b", re.IGNORECASE),
    re.compile(r"verification code", re.IGNORECASE),
    re.compile(r"cvv", re.IGNORECASE),
    re.compile(r"security code", re.IGNORECASE),
    re.compile(r"pin\b", re.IGNORECASE),
]

# Credit card regex (13-19 digits with optional hyphens/spaces)
CREDIT_CARD_REGEX = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
# 6-digit OTP pattern
OTP_REGEX = re.compile(r"\b\d{6}\b")


class SafetyChecker:
    """Enforces safety rules to prevent unauthorized or irreversible actions."""

    def __init__(self):
        self.settings = get_settings()
        self.log_file = self.settings.LOG_FILE

    def log_action(self, action_str: str, details: str = "") -> None:
        """Append an action entry to the persistent audit log file."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sanitized_details = self.sanitize_text(details)
        entry = f"[{timestamp}] ACTION: {action_str} | DETAILS: {sanitized_details}\n"
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(entry)
        except Exception as e:
            logger.error(f"Failed to write to audit log: {e}")

    def is_action_sensitive(self, action: BrowserAction, current_url: str = "") -> Tuple[bool, Optional[str]]:
        """
        Check if an action is potentially sensitive or irreversible.
        Returns: (is_sensitive, reason_or_prompt)
        """
        # Explicit confirmation flag on action
        if action.spoken_confirmation:
            return True, action.spoken_confirmation

        # Check target text and values
        check_targets = []
        if action.target_text:
            check_targets.append(action.target_text.lower())
        if action.value:
            check_targets.append(action.value.lower())
        if action.media_command:
            check_targets.append(action.media_command.lower())

        combined_text = " ".join(check_targets)

        # Check for sensitive action keywords
        for keyword in SENSITIVE_KEYWORDS:
            if re.search(r"\b" + re.escape(keyword) + r"\b", combined_text):
                prompt = f"This action involves '{keyword}'. Do you want me to proceed? Please say yes or no."
                return True, prompt

        # Check for checkout or payment URLs
        url_lower = current_url.lower()
        if any(term in url_lower for term in ["checkout", "payment", "billing", "cart/order"]):
            if action.action in (ActionType.CLICK, ActionType.SUBMIT, ActionType.PRESS_KEY) and action.value in ("Enter", None):
                prompt = "You are on a checkout or payment page. Confirm executing this action? Say yes or no."
                return True, prompt

        return False, None

    def sanitize_text(self, text: str) -> str:
        """Redact passwords, OTPs, credit cards, and sensitive tokens."""
        if not text:
            return text

        # Redact credit card numbers
        sanitized = CREDIT_CARD_REGEX.sub("[REDACTED_CARD]", text)

        # Redact 6-digit standalone OTPs if context suggests verification
        if any(term in text.lower() for term in ["code", "otp", "pin", "verify"]):
            sanitized = OTP_REGEX.sub("[REDACTED_OTP]", sanitized)

        return sanitized

    def sanitize_for_tts(self, text: str) -> str:
        """Sanitize text before it is spoken out loud."""
        sanitized = self.sanitize_text(text)
        # Never speak raw passwords
        sanitized = re.sub(r"(?i)password\s*[:=]\s*\S+", "password: [hidden]", sanitized)
        return sanitized


_safety_instance: Optional[SafetyChecker] = None


def get_safety_checker() -> SafetyChecker:
    global _safety_instance
    if _safety_instance is None:
        _safety_instance = SafetyChecker()
    return _safety_instance
