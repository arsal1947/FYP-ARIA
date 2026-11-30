# ARIA — Browser Automation Agent

A standalone, voice-controlled browser automation agent built for **ARIA** (final year computer assistant project). It listens to spoken commands, decomposes them into structured actions using an internal **LangGraph** loop, controls the user's real Chrome browser over the **Chrome DevTools Protocol (CDP)** using **Playwright**, and speaks back via **edge-tts**.

---

## Architecture Overview

```
                        ┌──────────────────────────────┐
                        │      Spoken Command          │
                        └──────────────┬───────────────┘
                                       │
                         [Wake Word: "Aria" + VAD]
                                       │
                                [Groq Whisper]
                                       │
                          async def handle_command(text)
                                       │
                                       ▼
        ┌─────────────────────────────────────────────────────────────┐
        │                 LangGraph Core Agent Loop                   │
        │                                                             │
        │    [1. Observe] ──► [2. Plan] ──► [3. Safety] ──► [4. Act]  │
        │          ▲                                           │      │
        │          └────────────── [5. Verify] ◄───────────────┘      │
        └──────────────────────────────┬──────────────────────────────┘
                                       │
                         AgentResult(success, message)
                                       │
                                 [edge-tts]
                                       │
                                       ▼
                           Spoken Audio Feedback
```

The system is decoupled into two clean layers:
1. **Core Browser Automation Engine (`core/`)**: Exposes a single public entry point:
   ```python
   async def handle_command(text: str) -> AgentResult
   ```
2. **Voice Interface Layer (`voice/`)**: Continuous microphone listener, wake word detection, Groq Whisper STT, and edge-tts playback with barge-in support.

---

## Chrome Profile Solution & Technical Analysis

### The Problem
Connecting automated browser tools (Playwright, Puppeteer) to a user's existing Chrome profile on Windows encounters two major platform security constraints:
1. **Chrome 136+ Remote Debugging Restriction**: Google explicitly disallows and ignores `--remote-debugging-port` when targeting the default user data directory (`%LOCALAPPDATA%\Google\Chrome\User Data`). This was introduced to block malware from silently exfiltrating cookies from active browser sessions.
2. **Windows App-Bound Encryption (Chrome 127+)**: Cookies and sensitive session tokens are sealed with Windows elevation service keys bound to the exact directory path. If you attempt to copy or symlink the default profile folder to a temporary location, decryption fails ("temporary key failure"), causing all sessions to be lost and logging you out everywhere.

### Our Solution: Dedicated Automation Profile (`AriaAutomation`)
To provide permanent session persistence without risking data corruption, file-lock collisions, or encryption failures:
- ARIA uses a dedicated profile path: `%LOCALAPPDATA%\Google\Chrome\AriaAutomation`.
- Your normal daily-driver Chrome (`Profile 1` at `%LOCALAPPDATA%\Google\Chrome\User Data\Profile 1`) is **completely untouched and isolated**.
- Both instances can run concurrently side-by-side without interference.
- **First-Run Login Flow**: The first time ARIA starts, it opens the automation profile. You log into your accounts (Google, GitHub, YouTube, etc.) once. Because of App-Bound Encryption, the sessions are encrypted specifically for this directory and **persist permanently across reboots**.

### Limitations & Trade-offs
- **One-time manual login**: You must log in to your accounts inside the ARIA Chrome window once during first-time setup (takes ~2–5 minutes).
- **Separate session storage**: Bookmarks or cookies added in your daily Chrome while ARIA is not running do not automatically synchronize to the automation profile.

---

## Installation & Setup

### 1. Prerequisites
- **Windows 10 / 11** (64-bit)
- **Python 3.11+**
- **Google Chrome** installed at `C:\Program Files\Google\Chrome\Application\chrome.exe`
- **Groq API Key** (free tier available at [console.groq.com](https://console.groq.com))

### 2. Install Dependencies
```bash
cd "e:\Arsal Folder\Anti-Gravity-Files"
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your settings:
```ini
# Groq API Key
GROQ_API_KEY=your_groq_api_key_here

# Groq Model Configuration
GROQ_PLANNING_MODEL=llama-3.3-70b-versatile
GROQ_VISION_MODEL=llama-3.2-11b-vision-preview
GROQ_WHISPER_MODEL=whisper-large-v3-turbo

# Chrome Settings (Windows)
CHROME_PATH=C:\Program Files\Google\Chrome\Application\chrome.exe
CHROME_AUTOMATION_DIR=%LOCALAPPDATA%\Google\Chrome\AriaAutomation
CDP_PORT=9222

# Voice Interface Settings
WAKE_WORD=aria
WAKE_WORD_VARIANTS=area,arya,eria,ario
TTS_VOICE=en-US-JennyNeural

# Agent Constraints
MAX_STEPS_PER_COMMAND=15
LOG_FILE=aria_agent.log
```

---

## Running the Agent

### Mode 1: Initial Account Login Setup
Run this once to open Chrome and log into your accounts:
```bash
python main.py --mode setup
```
Chrome will open with your dedicated `AriaAutomation` profile. Log into your Google, GitHub, or other accounts, then press Enter in the terminal to save.

### Mode 2: Text-Input Test Mode (No Microphone Needed)
Interact with the browser agent by typing natural language commands in the terminal:
```bash
python main.py --mode text
```
*(Or simply run `python main.py`)*

### Mode 3: Continuous Voice Control Loop
Start the hands-free voice control loop with wake word detection:
```bash
python main.py --mode voice
```
- Say **"Aria"** to wake up the assistant (listens for beep, then speak your command).
- Or speak wake word and command in one sentence: **"Aria, open YouTube"**.
- Say **"stop"** at any time to immediately interrupt speech playback or task execution (barge-in).

---

## Voice Control Keywords

| Keyword | Description |
| :--- | :--- |
| **"browser on"** | Enable the browser automation agent. |
| **"browser off"** | Temporarily disable the agent (ignores voice commands until re-enabled). |
| **"stop" / "cancel"** | Immediately halt TTS speech playback or abort active task. |
| **"undo"** | Reverse the last reversible action (e.g. close the newly opened tab). |
| **"repeat"** | Re-speak the last spoken response. |

---

## 10 Example Commands & Expected Behaviour

| # | Command | Expected Behaviour |
|---|---|---|
| **1** | `"Open YouTube"` | Opens `https://www.youtube.com` in a new tab without disturbing existing tabs. |
| **2** | `"Search for LangGraph tutorials"` | Navigates to Google search for "LangGraph tutorials". |
| **3** | `"Click the second result"` | Finds the 2nd search result link and clicks it. |
| **4** | `"Scroll down"` | Scrolls the page down by one viewport. |
| **5** | `"Scroll more"` | Relative command: scrolls down further based on previous state. |
| **6** | `"Go to the YouTube tab"` | Finds the open tab matching "YouTube" and switches focus to it. |
| **7** | `"Type 'Playwright automation' into search"` | Focuses the search input field and types the text. |
| **8** | `"Read the page title"` | Reads the current document title: *"The page title is: ... "* |
| **9** | `"Take a screenshot"` | Saves page screenshot to Windows Downloads folder with timestamp. |
| **10** | `"Search for Python, open the first result and scroll down"` | **Multi-step command**: Decomposed and executed sequentially step-by-step. |

---

## Safety & Security Features

- **Spoken Confirmation for Sensitive Actions**:
  Actions involving purchases, payments, checkout, deleting items, or sending emails/messages trigger an automatic voice confirmation prompt:
  > *"This action involves 'delete'. Do you want me to proceed? Please say yes or no."*
  Execution pauses until the user explicitly says **"yes"** or **"no"**.
- **Data Sanitization**:
  Passwords, OTPs, credit cards, and sensitive tokens are automatically redacted before being logged or spoken out loud via TTS.
- **Audit Logging**:
  All browser actions are recorded with timestamps to `aria_agent.log`.
- **Infinite Loop Guard**:
  Hard limit of 15 execution steps per command to prevent runaway loops.

---

## Integration Guide: Connecting to ARIA Orchestrator

When integrating this module into the main ARIA LangGraph multi-agent system:

### 1. Import the Entry Point
```python
from core.agent import handle_command
from core.models import AgentResult
```

### 2. Wrap as a LangGraph Node / Tool
In your master ARIA orchestrator graph:
```python
from typing import TypedDict
from core.agent import handle_command

class AriaMasterState(TypedDict):
    user_intent: str
    command_text: str
    agent_response: str
    active_agent: str

async def browser_agent_node(state: AriaMasterState) -> dict:
    """Invoked when master orchestrator routes task to the Browser Agent."""
    command = state["command_text"]
    result = await handle_command(command)
    
    return {
        "agent_response": result.message,
        "needs_clarification": result.needs_clarification,
        "clarification_prompt": result.clarification_question,
        "data": result.data
    }
```

### 3. Define as a Tool for Function Calling
```python
from langchain_core.tools import tool
from core.agent import handle_command

@tool
async def control_browser(command: str) -> str:
    """Control the user's Chrome browser to navigate, click, search, fill forms, and manage tabs."""
    result = await handle_command(command)
    return result.message
```

---

## Verification Test Suite

Run the automated verification scripts for each stage:

```bash
# Stage 1: Chrome connection & basic navigation
python tests/test_stage1.py

# Stage 2: Tab management, clicking, and typing
python tests/test_stage2.py

# Stage 3: Multi-step planning, ambiguity, relative commands, and safety
python tests/test_stage3.py

# Stage 4: Voice layer (Wake word, STT, TTS, Keywords)
python tests/test_stage4.py
```
