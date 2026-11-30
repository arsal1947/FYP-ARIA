"""Data models and schemas for ARIA Browser Automation Agent."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class AgentResult(BaseModel):
    """Unified result returned by handle_command."""
    success: bool = Field(..., description="Whether the command succeeded")
    message: str = Field(..., description="Spoken-friendly concise output message")
    needs_clarification: bool = Field(default=False, description="Whether the agent is asking for clarification")
    clarification_question: Optional[str] = Field(default=None, description="The clarification prompt to speak/display")
    data: Optional[Dict[str, Any]] = Field(default=None, description="Optional structured data (e.g. tab list, screenshot path)")

    def __str__(self) -> str:
        return self.message


class Element(BaseModel):
    """Interactive element identified on the page."""
    index: int = Field(..., description="1-based integer index for model referencing")
    role: str = Field(..., description="Element accessibility role (button, link, textbox, etc.)")
    name: str = Field(default="", description="Accessible name or label")
    text: str = Field(default="", description="Visible inner text")
    aria_label: Optional[str] = Field(default=None, description="ARIA label attribute")
    placeholder: Optional[str] = Field(default=None, description="Input placeholder")
    is_visible: bool = Field(default=True, description="Whether element is visible")
    css_hint: Optional[str] = Field(default=None, description="Selector hint or tag")


class PageSnapshot(BaseModel):
    """Compact representation of current browser page state."""
    title: str = Field(default="", description="Page title")
    url: str = Field(default="", description="Current URL")
    interactive_elements: List[Element] = Field(default_factory=list, description="Numbered interactive elements")
    text_content: str = Field(default="", description="Visible text summary (truncated)")
    aria_tree: str = Field(default="", description="Playwright aria snapshot YAML or outline")
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())


class TabInfo(BaseModel):
    """Information about an open browser tab."""
    index: int = Field(..., description="1-based index")
    title: str = Field(default="", description="Tab title")
    url: str = Field(default="", description="Tab URL")
    is_active: bool = Field(default=False, description="Whether this is the currently focused tab")
