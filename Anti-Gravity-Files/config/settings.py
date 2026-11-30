"""Configuration settings for ARIA Browser Automation Agent."""

import os
import platform
from typing import List, Optional, Union
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # Groq API
    GROQ_API_KEY: Optional[str] = Field(default=None)
    GROQ_PLANNING_MODEL: str = Field(default="openai/gpt-oss-120b")
    GROQ_VISION_MODEL: str = Field(default="openai/gpt-oss-120b")
    GROQ_WHISPER_MODEL: str = Field(default="whisper-large-v3-turbo")

    # Chrome & CDP
    CHROME_PATH: Optional[str] = Field(default=None)
    CHROME_AUTOMATION_DIR: Optional[str] = Field(default=None)
    CHROME_PROFILE_DIR: Optional[str] = Field(default=None)
    CDP_PORT: int = Field(default=9222)

    # Voice settings
    WAKE_WORD: str = Field(default="aria")
    WAKE_WORD_VARIANTS: Union[List[str], str] = Field(
        default_factory=lambda: ["area", "arya", "eria", "ario"]
    )
    TTS_VOICE: str = Field(default="en-US-JennyNeural")

    # Agent constraints & logging
    MAX_STEPS_PER_COMMAND: int = Field(default=15)
    LOG_FILE: str = Field(default="aria_agent.log")

    @field_validator("WAKE_WORD_VARIANTS", mode="after")
    @classmethod
    def parse_variants(cls, v):
        if isinstance(v, str):
            return [item.strip().lower() for item in v.split(",") if item.strip()]
        return v

    def get_chrome_path(self) -> str:
        """Returns the verified Chrome path or auto-detects it on Windows."""
        if self.CHROME_PATH and os.path.exists(self.CHROME_PATH):
            return self.CHROME_PATH

        # Auto-detect on Windows
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        for candidate in candidates:
            if os.path.exists(candidate):
                return candidate

        # Fallback to 'chrome' command
        return "chrome.exe" if platform.system() == "Windows" else "google-chrome"

    def get_automation_dir(self) -> str:
        """Returns the expanded automation profile directory."""
        if self.CHROME_AUTOMATION_DIR:
            return os.path.expandvars(self.CHROME_AUTOMATION_DIR)
        
        # Default dedicated profile on Windows
        return os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\AriaAutomation")

    def get_profile_dir(self) -> Optional[str]:
        """Returns the Chrome profile subdirectory name (e.g. 'Profile 1')."""
        return self.CHROME_PROFILE_DIR

    @property
    def cdp_url(self) -> str:
        return f"http://127.0.0.1:{self.CDP_PORT}"


_settings_instance: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance
