"""LLM planner generating structured action plans from natural language using Groq."""

import json
import logging
import re
import urllib.parse
from typing import Any, Dict, List, Optional
from groq import Groq

from config.settings import get_settings
from core.actions import ActionPlan, ActionType, BrowserAction
from core.models import PageSnapshot
from core.page_analyzer import PageAnalyzer, get_page_analyzer

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are the core intelligence of ARIA's Browser Automation Agent.
Your job is to translate the user's spoken command into a structured sequence of browser actions.

You receive:
1. The user's command.
2. The list of all open browser tabs: [tab_index] title='...' url='...' [ACTIVE]
3. The current page title, URL, and a numbered list of interactive elements: [index] <role> text='...' label='...' placeholder='...'.
4. Recent action history.

Output Format:
You MUST respond with pure JSON only matching this schema:
{
  "thought": "Brief chain-of-thought analysis",
  "actions": [
    {
      "action": "navigate | search_web | click | double_click | right_click | hover | type | press_key | clear_field | select_all | copy | paste | scroll | scroll_to_text | select_option | check | uncheck | new_tab | close_tab | switch_tab | list_tabs | go_back | go_forward | reload | read_title | read_text | read_results | media_control | screenshot | wait | done",
      "target_index": <int or null>,
      "target_text": "<string or null>",
      "value": "<string or null>",
      "direction": "up | down | top | bottom | page_up | page_down | null",
      "amount": <int or null>,
      "tab_identifier": "<string or null>",
      "media_command": "play | pause | mute | unmute | fullscreen | seek | null",
      "spoken_confirmation": "<prompt if action is sensitive, otherwise null>"
    }
  ],
  "needs_clarification": false,
  "clarification_question": null,
  "spoken_summary": "Short, direct spoken output (e.g. 'Opening YouTube.', 'Closing Anuv Jain tab.'). Never mention 'Aria' in the response."
}

Rules:
1. Multi-step: Decompose complex commands into sequential actions.
   Example: "Fill login: admin in username, pass123 in password, and click submit"
   -> action 1: type (target_text: "username", value: "admin")
   -> action 2: type (target_text: "password", value: "pass123")
   -> action 3: click (target_text: "submit")
2. Tabs: When the user asks to close, switch to, or inspect a specific tab by title or topic (e.g. 'close the tab on which Anuv Jain song is playing', 'switch to YouTube tab', 'close tab 2'):
   Use `close_tab` or `switch_tab` with `tab_identifier` set to the matching tab index or title.
3. Element selection: Prefer specifying `target_index` from the numbered list if an element clearly matches. Otherwise use `target_text`.
4. Automation vs Search: NEVER use search_web for browser control commands (closing tabs, switching tabs, clicking, typing, filling forms, scrolling, navigating). Only use search_web when the user specifically asks to search the web for information!
5. Relative commands: For "click it", "scroll more", "do that again", resolve the target using the action history.
6. Ambiguity: If multiple elements match or the target cannot be determined with confidence, set `needs_clarification: true` and provide a short, direct voice question in `clarification_question`. Do NOT guess.
7. Safety: If an action involves payments, purchasing, deleting, or sending/posting content, set `spoken_confirmation` with a short question asking for confirmation.
8. Spoken style: Keep `spoken_summary` very concise, clear, and direct. Do NOT say 'Aria' in the reply.
9. Clarification Follow-ups: When pending clarification context is provided, interpret the user's input as an answer to that specific question. Disambiguate between the choices mentioned in the question and select the corresponding target_index from the interactive elements list.
"""


class BrowserPlanner:
    """Plans multi-step browser actions using Groq LLM with heuristic fallbacks."""

    def __init__(self):
        self.settings = get_settings()
        self.analyzer: PageAnalyzer = get_page_analyzer()
        self._groq_client: Optional[Groq] = None

    def _get_client(self) -> Optional[Groq]:
        if self._groq_client is None and self.settings.GROQ_API_KEY:
            try:
                self._groq_client = Groq(api_key=self.settings.GROQ_API_KEY)
            except Exception as e:
                logger.error(f"Failed to initialize Groq client: {e}")
        return self._groq_client

    def is_automation_intent(self, text: str) -> bool:
        """Detect if command has browser automation intent (should NEVER default to Google search)."""
        clean = text.lower().strip()
        words = set(re.findall(r"\b[a-z0-9_\-]+\b", clean))
        automation_keywords = {
            "tab", "tabs", "window", "close", "shut", "kill", "exit", "dismiss",
            "open", "click", "tap", "fill", "type", "enter", "write", "input",
            "select", "check", "uncheck", "choose", "pick", "submit", "press",
            "hit", "scroll", "read", "copy", "paste", "clear", "empty", "erase",
            "screenshot", "reload", "refresh", "back", "forward", "history",
            "button", "link", "links", "result", "results", "item", "one",
            "first", "second", "third", "fourth", "fifth", "1st", "2nd", "3rd", "4th", "5th",
            "menu", "form", "field", "box", "dropdown", "checkbox", "radio", "page",
            "browser", "url", "navigate", "visit", "goto", "play", "pause", "video",
            "song", "audio", "fullscreen", "mute", "unmute", "login", "signin",
            "sign-in", "log-in"
        }
        return bool(words & automation_keywords)

    def _resolve_clarification_heuristic(
        self,
        command: str,
        snapshot: PageSnapshot,
        pending_clarification: Dict[str, Any]
    ) -> Optional[ActionPlan]:
        cmd = command.strip().lower()
        if not snapshot.interactive_elements:
            return None

        # Detect top/first vs bottom/second
        is_top = bool(re.search(r"\b(?:top|first|1st|upper|higher|navigation|nav|header)\b", cmd))
        is_bottom = bool(re.search(r"\b(?:bottom|second|2nd|lower|further\s+down|down|footer)\b", cmd))

        # Extract target term from pending question or original command
        q = pending_clarification.get("question", "")
        orig = pending_clarification.get("original_command", "")

        target_terms = re.findall(r"['\"](.*?)['\"]", q)
        if not target_terms:
            clean_orig = re.sub(r"\b(?:open|click|go\s+to|visit|the|section|page|link|tab)\b", "", orig, flags=re.IGNORECASE).strip()
            if clean_orig:
                target_terms = [clean_orig]

        if not target_terms:
            return None

        # Find matching interactive elements
        candidates = []
        for term in target_terms:
            t_clean = term.lower().strip()
            if len(t_clean) < 2:
                continue
            for el in snapshot.interactive_elements:
                el_txt = (el.text + " " + (el.aria_label or "")).lower()
                if t_clean in el_txt and el not in candidates:
                    candidates.append(el)

        if not candidates:
            return None

        # Sort by appearance (top to bottom)
        chosen_el = None
        if is_top and not is_bottom:
            chosen_el = candidates[0]
        elif is_bottom and not is_top:
            chosen_el = candidates[-1] if len(candidates) > 1 else candidates[0]
        elif len(candidates) == 1:
            chosen_el = candidates[0]

        if chosen_el:
            desc = chosen_el.text or (f"element {chosen_el.index}")
            return ActionPlan(
                thought=f"Resolved clarification '{command}' to element [{chosen_el.index}] '{desc}'",
                actions=[BrowserAction(
                    action=ActionType.CLICK,
                    target_index=chosen_el.index,
                    target_text=desc
                )],
                spoken_summary=f"Opening {desc}."
            )

        return None

    async def plan(
        self,
        command: str,
        snapshot: PageSnapshot,
        action_history: List[Dict[str, Any]],
        open_tabs: Optional[List[Any]] = None,
        pending_clarification: Optional[Dict[str, Any]] = None,
    ) -> ActionPlan:
        """Generate an ActionPlan from natural language input.
        
        Tries fast heuristic matching first for common commands,
        then falls back to LLM planning for complex/ambiguous inputs.
        """
        # If there is a pending clarification, try resolving it first
        if pending_clarification:
            clarification_plan = self._resolve_clarification_heuristic(command, snapshot, pending_clarification)
            if clarification_plan:
                logger.info(f"Resolved pending clarification via heuristics: {command}")
                return clarification_plan

        # Try fast heuristic planner first (handles common commands instantly)
        heuristic_plan = self._plan_with_heuristics(command, snapshot, action_history, open_tabs)
        
        # If heuristics produced a specific plan and it doesn't need clarification,
        # use it immediately without calling the LLM
        if (
            heuristic_plan.actions 
            and not self._is_generic_fallback(heuristic_plan, command)
            and not heuristic_plan.needs_clarification
        ):
            logger.info(f"Heuristic planner handled command: {command}")
            return heuristic_plan

        # For complex commands, use LLM planning if available
        client = self._get_client()
        if client:
            try:
                llm_plan = await self._plan_with_llm(
                    command=command,
                    snapshot=snapshot,
                    action_history=action_history,
                    client=client,
                    open_tabs=open_tabs,
                    pending_clarification=pending_clarification
                )
                # Verify that LLM did not hallucinate a SEARCH_WEB for an automation command
                if self.is_automation_intent(command):
                    for act in llm_plan.actions:
                        if act.action == ActionType.SEARCH_WEB and not any(w in command.lower() for w in ["search for", "google for", "look up"]):
                            val = act.value or ""
                            if val.startswith(("http://", "https://")) or ("." in val and not " " in val):
                                act.action = ActionType.NAVIGATE
                            else:
                                act.action = ActionType.CLICK
                                act.target_text = val
                return llm_plan
            except Exception as e:
                logger.warning(f"LLM planning failed with error: {e}. Falling back...")

        # Automation Guard: If command has automation intent, NEVER default to searching Google
        if self.is_automation_intent(command) and (not heuristic_plan.actions or self._is_generic_fallback(heuristic_plan, command)):
            return ActionPlan(
                thought=f"Could not execute automation command '{command}' without clarification.",
                actions=[],
                needs_clarification=True,
                clarification_question=f"I couldn't identify the browser target for '{command}'. Could you clarify?",
                spoken_summary="Could you clarify which tab or element you mean?"
            )

        # Return whatever heuristics produced (including clarification if action couldn't be resolved)
        return heuristic_plan

    def _is_generic_fallback(self, plan: ActionPlan, command: str) -> bool:
        """Check if the heuristic plan is just the generic search fallback."""
        if len(plan.actions) == 1:
            action = plan.actions[0]
            if (action.action == ActionType.SEARCH_WEB 
                and action.value == command
                and plan.thought and plan.thought.startswith("Defaulting to")):
                return True
        return False

    async def _plan_with_llm(
        self,
        command: str,
        snapshot: PageSnapshot,
        action_history: List[Dict[str, Any]],
        client: Groq,
        open_tabs: Optional[List[Any]] = None,
        pending_clarification: Optional[Dict[str, Any]] = None,
    ) -> ActionPlan:
        formatted_snapshot = self.analyzer.format_snapshot_for_prompt(snapshot)

        history_lines = []
        for item in action_history[-4:]:
            history_lines.append(f"- Action: {item.get('action')} | Target: {item.get('target')} | Result: {item.get('result')}")
        history_str = "\n".join(history_lines) if history_lines else "(None)"

        tabs_lines = []
        if open_tabs:
            for t in open_tabs:
                active_str = " [ACTIVE]" if getattr(t, "is_active", False) else ""
                tabs_lines.append(f"- Tab {getattr(t, 'index', '?')}: '{getattr(t, 'title', '')}' ({getattr(t, 'url', '')}){active_str}")
        tabs_str = "\n".join(tabs_lines) if tabs_lines else "(No open tabs list available)"

        clarification_str = ""
        if pending_clarification:
            clarification_str = f"""
[PENDING CLARIFICATION CONTEXT]
You previously asked the user for clarification:
- Question: "{pending_clarification.get('question')}"
- Original Command: "{pending_clarification.get('original_command')}"
The user's current input below is their answer to this question: "{command}".
Resolve their choice and select the matching target_index from the active page's interactive elements.
If the command is an unrelated new command, ignore the clarification and execute the new command.
"""

        user_content = f"""Open Browser Tabs:
{tabs_str}

Current Active Page State:
{formatted_snapshot}

Recent Action History:
{history_str}
{clarification_str}
User Spoken Command:
"{command}"
"""

        candidate_models = [
            self.settings.GROQ_PLANNING_MODEL,
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
            "groq/compound"
        ]
        candidate_models = list(dict.fromkeys(candidate_models))

        for model_name in candidate_models:
            try:
                response = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_content}
                    ],
                    temperature=0.1,
                    response_format={"type": "json_object"}
                )
                raw_json = response.choices[0].message.content or "{}"
                data = json.loads(raw_json)
                logger.info(f"LLM planning succeeded using model: {model_name}")
                return ActionPlan(**data)
            except Exception as e:
                logger.warning(f"Planning with model {model_name} failed: {e}. Trying next fallback...")
                continue

        raise RuntimeError("All LLM planning candidate models failed.")

    def _clean_navigation_target(self, target: str) -> str:
        """Strip conversational filler from navigation targets.
        
        Examples:
            'youtube on that tab' → 'youtube'
            'google on the new tab' → 'google'
            'github on it' → 'github'
        """
        # Remove trailing filler phrases about tabs/windows
        filler_patterns = [
            r"\s+on\s+(?:that|this|the|a|the\s+new|a\s+new|new)\s+tab$",
            r"\s+on\s+(?:that|this|the|a|the\s+new|a\s+new|new)\s+window$",
            r"\s+on\s+it$",
            r"\s+in\s+(?:that|this|the|a|the\s+new|a\s+new|new)\s+tab$",
            r"\s+in\s+(?:that|this|the|a|the\s+new|a\s+new|new)\s+window$",
            r"\s+in\s+it$",
            r"\s+here$",
            r"\s+please$",
        ]
        cleaned = target.lower().strip()
        for pattern in filler_patterns:
            cleaned = re.sub(pattern, "", cleaned).strip()
        
        # Remove leading articles
        cleaned = re.sub(r"^(?:the|a|an)\s+", "", cleaned).strip()
        
        return cleaned or target

    def _plan_with_heuristics(
        self,
        command: str,
        snapshot: PageSnapshot,
        action_history: List[Dict[str, Any]],
        open_tabs: Optional[List[Any]] = None,
    ) -> ActionPlan:
        """Fast, deterministic fallback parser for common browser commands."""
        clean_cmd = command.strip()
        cmd = clean_cmd.lower()

        # Step 0: Detect if the command requests a NEW TAB (prefix or suffix)
        wants_new_tab = False
        core_cmd = clean_cmd

        # Check for tab suffix e.g. "play jhol song on the new tab", "open youtube in a new tab"
        tab_suffix_pattern = r"\s+(?:on|in)\s+(?:the\s+new|a\s+new|new|another|a\s+fresh|fresh)\s+tab$"
        if re.search(tab_suffix_pattern, cmd):
            wants_new_tab = True
            core_cmd = re.sub(tab_suffix_pattern, "", clean_cmd, flags=re.IGNORECASE).strip()

        # Check for tab prefix e.g. "in a new tab open youtube", "on new tab, play jhol"
        tab_prefix_pattern = r"^(?:in|on)\s+(?:the\s+new|a\s+new|new|another|a\s+fresh|fresh)\s+tab(?:,?\s+and\s+|,?\s+then\s+|,\s*|\s+)"
        if re.search(tab_prefix_pattern, cmd):
            wants_new_tab = True
            core_cmd = re.sub(tab_prefix_pattern, "", clean_cmd, flags=re.IGNORECASE).strip()

        # Multi-step command splitting (e.g. "open new tab and open youtube on that tab")
        if not any(phrase in core_cmd.lower() for phrase in ["drag and drop", "between", "both", "close the browser", "close browser", "exit browser", "quit browser"]):
            split_pattern = r"\s*(?:;\s*|,\s*and\s*|\s+and\s+then\s+|\s+then\s+|,\s*|\s+and\s+)\s*"
            sub_parts = [p.strip() for p in re.split(split_pattern, core_cmd) if p.strip()]
            if len(sub_parts) > 1:
                combined_actions: List[BrowserAction] = []
                for sub in sub_parts:
                    sub_plan = self._plan_single_heuristic(sub, snapshot, action_history, open_tabs)
                    if sub_plan and sub_plan.actions:
                        combined_actions.extend(sub_plan.actions)
                if len(combined_actions) > 1:
                    if wants_new_tab and combined_actions[0].action != ActionType.NEW_TAB:
                        combined_actions.insert(0, BrowserAction(action=ActionType.NEW_TAB))
                    return ActionPlan(
                        thought=f"Decomposed multi-step command into {len(combined_actions)} sequential actions.",
                        actions=combined_actions,
                        spoken_summary=f"Executing {len(combined_actions)} actions."
                    )

        # Plan the core command
        plan = self._plan_single_heuristic(core_cmd, snapshot, action_history, open_tabs)

        # Prepend NEW_TAB if user asked for a new tab and plan doesn't already open one
        if wants_new_tab and plan.actions and plan.actions[0].action != ActionType.NEW_TAB:
            plan.actions.insert(0, BrowserAction(action=ActionType.NEW_TAB))
            if plan.spoken_summary:
                summary = plan.spoken_summary.rstrip(".")
                plan.spoken_summary = f"{summary} in a new tab."
            plan.thought = f"Opened new tab: {plan.thought}"

        return plan

    def _plan_single_heuristic(
        self,
        command: str,
        snapshot: PageSnapshot,
        action_history: List[Dict[str, Any]],
        open_tabs: Optional[List[Any]] = None,
    ) -> ActionPlan:
        """Parse a single atomic browser command."""
        cmd = command.strip().lower()

        # Relative commands
        if cmd in ("scroll more", "scroll down more", "more down", "scroll further"):
            return ActionPlan(
                thought="Relative scroll down",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="down", amount=800)],
                spoken_summary="Scrolling down more."
            )
        if cmd in ("scroll up more", "more up"):
            return ActionPlan(
                thought="Relative scroll up",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="up", amount=800)],
                spoken_summary="Scrolling up more."
            )
        if cmd in ("do that again", "again", "repeat that", "repeat that action"):
            if action_history:
                last = action_history[-1]
                last_action_name = last.get("action")
                for at in ActionType:
                    if at.value == last_action_name:
                        return ActionPlan(
                            thought=f"Repeating previous action: {last_action_name}",
                            actions=[BrowserAction(action=at, target_text=last.get("target"))],
                            spoken_summary=f"Repeating {last_action_name}."
                        )
            return ActionPlan(
                thought="No previous action to repeat",
                actions=[BrowserAction(action=ActionType.WAIT, amount=1)],
                spoken_summary="No previous action to repeat."
            )

        if cmd in ("click it", "click that", "tap it"):
            if action_history:
                for last in reversed(action_history):
                    if last.get("target"):
                        return ActionPlan(
                            thought=f"Clicking previous target: {last['target']}",
                            actions=[BrowserAction(action=ActionType.CLICK, target_text=last["target"])],
                            spoken_summary=f"Clicking {last['target']}."
                        )
            return ActionPlan(
                thought="No previous target found",
                actions=[],
                needs_clarification=True,
                clarification_question="What would you like me to click?",
                spoken_summary="What would you like me to click?"
            )

        # 1. Tab controls
        if cmd in (
            "new tab", "open new tab", "open a new tab", "open the new tab",
            "create new tab", "create a new tab", "create the new tab",
            "fresh tab", "open fresh tab", "open a fresh tab"
        ):
            return ActionPlan(
                thought="Open new tab",
                actions=[BrowserAction(action=ActionType.NEW_TAB)],
                spoken_summary="Opened new tab."
            )

        # Close all tabs and/or close browser
        close_all_or_browser_match = re.match(
            r"^(?:close|kill|exit|shut(?:\s+down)?|quit)\s+(?:all\s+(?:the\s+)?tabs\s+and\s+(?:close\s+)?(?:the\s+)?browser(?:\s+also)?|all\s+(?:the\s+)?tabs|the\s+browser(?:\s+also)?|browser(?:\s+also)?|everything)$",
            cmd
        )
        if close_all_or_browser_match or cmd in (
            "close browser", "close the browser", "close all tabs", "close all the tabs",
            "exit browser", "quit browser", "close all the tabs and close the browser also",
            "close all tabs and close the browser", "close everything", "close all"
        ):
            wants_close_browser = any(w in cmd for w in ["browser", "exit", "quit", "everything"])
            if wants_close_browser:
                return ActionPlan(
                    thought="Close all tabs and close the browser",
                    actions=[BrowserAction(action=ActionType.CLOSE_BROWSER)],
                    spoken_summary="Closing all tabs and closing the browser."
                )
            else:
                return ActionPlan(
                    thought="Close all open tabs",
                    actions=[BrowserAction(action=ActionType.CLOSE_ALL_TABS)],
                    spoken_summary="Closing all tabs."
                )

        # Specific tab closing (e.g. "close the tab on which Anuv Jain song is playing", "close youtube tab", "close tab 2")
        close_tab_match = re.match(
            r"^(?:close|kill|exit|shut)(?:\s+down)?\s+(?:the\s+)?(?:tab\s+(?:on\s+which|where|with|which|for)\s+|tab\s+)?(.+?)(?:\s+tab)?$", cmd
        )
        if close_tab_match and ("tab" in cmd or any(w in cmd for w in ["playing", "open", "running", "youtube", "music", "song", "video"])):
            identifier = close_tab_match.group(1).strip()
            if identifier in ("", "the", "this", "current", "active", "this tab", "current tab", "the tab"):
                return ActionPlan(
                    thought="Close current tab",
                    actions=[BrowserAction(action=ActionType.CLOSE_TAB)],
                    spoken_summary="Closing current tab."
                )
            cleaned_id = identifier
            for f in sorted(["on which", "where", "with", "song is playing", "video is playing", "is playing", "song", "video", "music", "is open", "the tab"], key=len, reverse=True):
                cleaned_id = re.sub(r"\b" + re.escape(f) + r"\b", " ", cleaned_id).strip()
            return ActionPlan(
                thought=f"Close tab matching '{cleaned_id or identifier}'",
                actions=[BrowserAction(action=ActionType.CLOSE_TAB, tab_identifier=cleaned_id or identifier)],
                spoken_summary=f"Closing {cleaned_id or identifier} tab."
            )

        if cmd in (
            "close tab", "close this tab", "close the tab", "close current tab",
            "close active tab"
        ):
            return ActionPlan(
                thought="Close tab",
                actions=[BrowserAction(action=ActionType.CLOSE_TAB)],
                spoken_summary="Closing current tab."
            )
        if cmd in ("list tabs", "show tabs", "what tabs are open", "tabs"):
            return ActionPlan(
                thought="List tabs",
                actions=[BrowserAction(action=ActionType.LIST_TABS)],
                spoken_summary="Listing open tabs."
            )
        if cmd in ("next tab", "switch to next tab"):
            return ActionPlan(
                thought="Switch to next tab",
                actions=[BrowserAction(action=ActionType.SWITCH_TAB, tab_identifier="next")],
                spoken_summary="Switched to next tab."
            )
        if cmd in ("previous tab", "prev tab", "switch to previous tab"):
            return ActionPlan(
                thought="Switch to previous tab",
                actions=[BrowserAction(action=ActionType.SWITCH_TAB, tab_identifier="previous")],
                spoken_summary="Switched to previous tab."
            )

        # Tab switching patterns (handles YouTube tabs by song name, documentary, index, etc.)
        # e.g. "open the youtube tab where that jhol song is playing", "switch to documentary tab", "go to tab 2"
        tab_switch_pattern = (
            r"^(?:switch\s+to|go\s+to|focus|open)\s+(?:the\s+)?(?:youtube\s+|yt\s+)?tab\s+(?:on\s+which|where|with|which|for|playing)\s+(.+)$"
            r"|^(?:switch\s+to|go\s+to|focus|open)\s+(?:the\s+)?(.+?)\s+tab$"
            r"|^(?:switch\s+to|go\s+to|focus)\s+(?:the\s+)?tab\s+(.+)$"
        )
        tab_switch_m = re.match(tab_switch_pattern, cmd)
        if tab_switch_m:
            target_raw = next(g for g in tab_switch_m.groups() if g is not None).strip()
            cleaned_target = target_raw
            for w in ["where that", "on which", "is playing", "song is playing", "video is playing", "song", "video"]:
                cleaned_target = re.sub(r"\b" + re.escape(w) + r"\b", " ", cleaned_target)
            cleaned_target = re.sub(r"\s+", " ", cleaned_target).strip()
            return ActionPlan(
                thought=f"Switch to tab matching '{target_raw}'",
                actions=[BrowserAction(action=ActionType.SWITCH_TAB, tab_identifier=target_raw)],
                spoken_summary=f"Switching to {cleaned_target or target_raw} tab."
            )

        # --- 1.5 Ordinal Result & Link Selection ---
        # e.g. "open the first", "open the first link", "open first result", "click the first", "click link 1", "first link"
        ordinal_words_map = {
            "first": 1, "1st": 1, "one": 1,
            "second": 2, "2nd": 2, "two": 2,
            "third": 3, "3rd": 3, "three": 3,
            "fourth": 4, "4th": 4, "four": 4,
            "fifth": 5, "5th": 5, "five": 5,
            "sixth": 6, "6th": 6, "six": 6,
            "seventh": 7, "7th": 7, "seven": 7,
            "eighth": 8, "8th": 8, "eight": 8,
            "ninth": 9, "9th": 9, "nine": 9,
            "tenth": 10, "10th": 10, "ten": 10,
        }
        ordinal_patterns = [
            r"^(?:open|click|click\s+on|tap|tap\s+on|select|visit)\s+(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|seventh|7th|eighth|8th|ninth|9th|tenth|10th)(?:\s+(?:search\s+result|result|link|website|page|item|one))?$",
            r"^(?:open|click|click\s+on|tap|tap\s+on|select)\s+(?:the\s+)?(?:search\s+result|result|link|website|item)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)$",
            r"^(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)\s+(?:search\s+result|result|link|website|item|one)$",
        ]
        for pat in ordinal_patterns:
            m = re.match(pat, cmd)
            if m:
                raw_ord = m.group(1).lower().strip()
                ord_num = int(raw_ord) if raw_ord.isdigit() else ordinal_words_map.get(raw_ord, 1)
                ord_word = [k for k, v in ordinal_words_map.items() if v == ord_num and not k.isdigit() and len(k) > 2][0]
                is_search_page = any(eng in (snapshot.url or "").lower() for eng in ["google.", "bing.", "duckduckgo.", "search"]) or "search" in (snapshot.title or "").lower()
                target_desc = f"{ord_word} search result" if is_search_page else f"{ord_word} link"
                return ActionPlan(
                    thought=f"Select {target_desc} (index {ord_num}) on page",
                    actions=[BrowserAction(
                        action=ActionType.CLICK,
                        target_text=target_desc,
                        value=str(ord_num)
                    )],
                    spoken_summary=f"Opening {ord_word} {'result' if is_search_page else 'link'}."
                )

        # Pre-compute navigation match (needed to guard simple play pattern below)
        open_match = re.match(r"^(?:open|go\s+to|navigate\s+to|visit)\s+(.+)$", cmd)

        # 2. YouTube channel navigation (e.g. "open campus x youtube channel", "open campus x channel on youtube")
        yt_channel_match = (
            re.match(r"^(?:open|go\s+to|visit|navigate\s+to)\s+(?:the\s+)?(.+?)\s+(?:youtube|yt)\s+channel$", cmd)
            or re.match(r"^(?:open|go\s+to|visit|navigate\s+to)\s+(?:the\s+)?(.+?)\s+channel\s+on\s+youtube$", cmd)
            or re.match(r"^(?:open|go\s+to|visit|navigate\s+to)\s+(?:the\s+)?(.+?)\s+channel$", cmd)
            or re.match(r"^(?:open|go\s+to|visit|navigate\s+to)\s+(?:the\s+)?(.+?)\s+(?:on|in)\s+youtube$", cmd)
        )
        if yt_channel_match:
            channel_name = yt_channel_match.group(1).strip()
            if channel_name.lower() not in ("youtube", "yt"):
                encoded = urllib.parse.quote(channel_name)
                yt_url = f"https://www.youtube.com/results?search_query={encoded}+channel"
                return ActionPlan(
                    thought=f"Navigate to YouTube channel: {channel_name}",
                    actions=[
                        BrowserAction(action=ActionType.NAVIGATE, value=yt_url),
                        BrowserAction(action=ActionType.WAIT, amount=2),
                        BrowserAction(
                            action=ActionType.CLICK,
                            target_text=f"{channel_name} channel",
                            target_index=None
                        ),
                    ],
                    spoken_summary=f"Opening {channel_name} YouTube channel."
                )

        # 3. YouTube play/search (e.g. "play Jhol song on youtube", "play Jhol song", "search X on youtube")
        youtube_play_match = re.match(
            r"^(?:play|watch|listen\s+to)\s+(?:the\s+)?(.+?)\s+(?:on|in|from)\s+youtube$", cmd
        )
        youtube_search_match = re.match(
            r"^(?:search|look\s+up|find)\s+(.+?)\s+(?:on|in)\s+youtube$", cmd
        )
        youtube_open_play_match = re.match(
            r"^open\s+youtube\s+and\s+(?:play|watch|search|search\s+for|find)\s+(.+)$", cmd
        )
        simple_play_match = re.match(
            r"^(?:play|watch|listen\s+to)\s+(?:the\s+)?(.+)$", cmd
        )

        yt_query = None
        if youtube_play_match:
            yt_query = youtube_play_match.group(1).strip()
        elif youtube_search_match:
            yt_query = youtube_search_match.group(1).strip()
        elif youtube_open_play_match:
            yt_query = youtube_open_play_match.group(1).strip()
        elif simple_play_match and not open_match:
            # "play X" defaults to YouTube
            yt_query = simple_play_match.group(1).strip()

        if yt_query:
            encoded_query = urllib.parse.quote(yt_query)
            yt_search_url = f"https://www.youtube.com/results?search_query={encoded_query}"
            return ActionPlan(
                thought=f"Play '{yt_query}' on YouTube: navigate to YouTube search then click first video",
                actions=[
                    BrowserAction(action=ActionType.NAVIGATE, value=yt_search_url),
                    BrowserAction(action=ActionType.WAIT, amount=2),
                    BrowserAction(
                        action=ActionType.CLICK,
                        target_text="first video result",
                        target_index=None
                    ),
                ],
                spoken_summary=f"Playing {yt_query} on YouTube."
            )

        # 4. Navigation & Web Service Shortcuts
        if open_match:
            raw_target = open_match.group(1).strip()
            # If user said "open new tab" / "open the new tab"
            if raw_target.lower() in ("new tab", "a new tab", "the new tab", "another tab", "fresh tab"):
                return ActionPlan(
                    thought="Open new tab",
                    actions=[BrowserAction(action=ActionType.NEW_TAB)],
                    spoken_summary="Opened new tab."
                )

            clean_target = self._clean_navigation_target(raw_target)
            target_lower = clean_target.lower()

            # Guard: check if target is an ordinal reference
            if any(ord_w in target_lower for ord_w in ["first link", "first result", "the first", "1st link", "1st result", "second link", "2nd result", "link 1", "result 1"]):
                is_search_page = any(eng in (snapshot.url or "").lower() for eng in ["google.", "bing.", "duckduckgo.", "search"]) or "search" in (snapshot.title or "").lower()
                desc = "first search result" if is_search_page else "first link"
                return ActionPlan(
                    thought=f"Clicking ordinal target: '{clean_target}'",
                    actions=[BrowserAction(action=ActionType.CLICK, target_text=desc, value="1")],
                    spoken_summary=f"Opening {desc}."
                )

            # Check if target matches an element on the CURRENT page (e.g. user says 'open PUCIT' while viewing search results)
            page_matches = []
            if snapshot.interactive_elements and target_lower not in ("google", "youtube", "github", "reddit", "facebook", "twitter", "wikipedia", "amazon", "netflix", "new tab"):
                for el in snapshot.interactive_elements:
                    el_txt = el.text.lower()
                    el_aria = (el.aria_label or "").lower()
                    if target_lower == el_txt or target_lower in el_txt or (el_aria and target_lower in el_aria):
                        page_matches.append(el)

            if page_matches:
                best_match = page_matches[0]
                return ActionPlan(
                    thought=f"Target '{clean_target}' matches element {best_match.index} ('{best_match.text[:30]}') on current page.",
                    actions=[BrowserAction(
                        action=ActionType.CLICK,
                        target_index=best_match.index,
                        target_text=clean_target
                    )],
                    spoken_summary=f"Opening {clean_target}."
                )

            # Validate if it's a true navigation target (URL, domain, or known service)
            known_services = {
                "youtube", "google", "github", "reddit", "gmail", "twitter", "x",
                "wikipedia", "facebook", "instagram", "linkedin", "whatsapp", "netflix",
                "amazon", "spotify", "stackoverflow", "chatgpt"
            }
            is_url = clean_target.startswith(("http://", "https://", "www."))
            is_domain = bool(re.match(r"^([a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(/.*)?$", clean_target))
            is_service = target_lower in known_services or any(s in target_lower.split() for s in known_services)

            if is_url or is_domain or is_service:
                return ActionPlan(
                    thought=f"Direct navigation to {clean_target}",
                    actions=[BrowserAction(action=ActionType.NAVIGATE, value=clean_target)],
                    spoken_summary=f"Opening {clean_target}."
                )

            # If not URL/domain/service, check if command has automation intent
            if self.is_automation_intent(clean_target):
                return ActionPlan(
                    thought=f"Target '{clean_target}' has browser automation intent, seeking clarification.",
                    actions=[],
                    needs_clarification=True,
                    clarification_question=f"I couldn't find '{clean_target}' on this page or as a web address. Could you clarify?",
                    spoken_summary=f"Could not find {clean_target}."
                )

        # 3. Search
        search_match = re.match(r"^(?:search(?:\s+(?:for|on\s+google\s+for))?|google)\s+(.+)$", cmd)
        if search_match:
            query = search_match.group(1).strip()
            return ActionPlan(
                thought=f"Web search for {query}",
                actions=[BrowserAction(action=ActionType.SEARCH_WEB, value=query)],
                spoken_summary=f"Searching for {query}."
            )

        # 4. History controls
        if cmd in ("back", "go back", "previous page"):
            return ActionPlan(
                thought="Go back",
                actions=[BrowserAction(action=ActionType.GO_BACK)],
                spoken_summary="Going back."
            )
        if cmd in ("forward", "go forward", "next page"):
            return ActionPlan(
                thought="Go forward",
                actions=[BrowserAction(action=ActionType.GO_FORWARD)],
                spoken_summary="Going forward."
            )
        if cmd in ("reload", "refresh", "reload page"):
            return ActionPlan(
                thought="Reload page",
                actions=[BrowserAction(action=ActionType.RELOAD)],
                spoken_summary="Reloading page."
            )

        # 5. Scrolling
        if "scroll down" in cmd or cmd == "down":
            return ActionPlan(
                thought="Scroll down",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="down")],
                spoken_summary="Scrolling down."
            )
        if "scroll up" in cmd or cmd == "up":
            return ActionPlan(
                thought="Scroll up",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="up")],
                spoken_summary="Scrolling up."
            )
        if "scroll to top" in cmd or "top of page" in cmd:
            return ActionPlan(
                thought="Scroll to top",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="top")],
                spoken_summary="Scrolled to top."
            )
        if "scroll to bottom" in cmd or "bottom of page" in cmd:
            return ActionPlan(
                thought="Scroll to bottom",
                actions=[BrowserAction(action=ActionType.SCROLL, direction="bottom")],
                spoken_summary="Scrolled to bottom."
            )

        # 6. Reading
        if "read title" in cmd or "page title" in cmd or "what page is this" in cmd:
            return ActionPlan(
                thought="Read page title",
                actions=[BrowserAction(action=ActionType.READ_TITLE)],
                spoken_summary="Reading page title."
            )
        if "read text" in cmd or "read page" in cmd or "what does it say" in cmd:
            return ActionPlan(
                thought="Read visible text",
                actions=[BrowserAction(action=ActionType.READ_TEXT)],
                spoken_summary="Reading page content."
            )
        if "read results" in cmd or "first results" in cmd:
            return ActionPlan(
                thought="Read search results",
                actions=[BrowserAction(action=ActionType.READ_RESULTS)],
                spoken_summary="Reading search results."
            )

        # 7. Screenshot
        if "screenshot" in cmd or "capture screen" in cmd:
            return ActionPlan(
                thought="Take screenshot",
                actions=[BrowserAction(action=ActionType.SCREENSHOT)],
                spoken_summary="Taking screenshot."
            )

        # 8. Press key or shortcut
        press_match = re.match(r"^(?:press|hit)(?:\s+key)?\s+(.+)$", cmd)
        known_keys = {"enter", "tab", "escape", "esc", "backspace", "delete", "space", "up", "down", "left", "right"}
        if press_match:
            candidate = press_match.group(1).strip()
            if candidate.lower() in known_keys or "+" in candidate or candidate.lower().startswith(("ctrl", "alt", "shift", "meta")):
                return ActionPlan(
                    thought=f"Press key {candidate}",
                    actions=[BrowserAction(action=ActionType.PRESS_KEY, value=candidate)],
                    spoken_summary=f"Pressed {candidate}."
                )

        # 9. Clicking (with safety and ambiguity handling)
        click_match = re.match(r"^(?:click|tap)\s+(?:on\s+)?(.+)$", cmd)
        if click_match:
            target = click_match.group(1).strip()

            # Check safety first: sensitive/destructive actions require confirmation
            for term in ["delete", "remove", "buy", "purchase", "pay", "checkout", "transfer", "reset"]:
                if term in target.lower():
                    prompt = f"This action involves '{term}'. Do you want me to proceed? Please say yes or no."
                    return ActionPlan(
                        thought=f"Sensitive action detected on '{target}'",
                        actions=[BrowserAction(
                            action=ActionType.CLICK,
                            target_text=target,
                            spoken_confirmation=prompt
                        )],
                        spoken_summary=prompt
                    )

            matched_elements = [
                el for el in snapshot.interactive_elements
                if target in el.text.lower() or (el.aria_label and target in el.aria_label.lower())
            ]

            # Ambiguity handling: too many matches
            if len(matched_elements) > 3:
                return ActionPlan(
                    thought=f"Ambiguous: found {len(matched_elements)} elements matching '{target}'",
                    actions=[],
                    needs_clarification=True,
                    clarification_question=f"I found {len(matched_elements)} items matching '{target}'. Which one would you like me to click?",
                    spoken_summary=f"Multiple elements match {target}."
                )

            # Target not found at all
            if len(matched_elements) == 0 and snapshot.interactive_elements and target not in snapshot.text_content.lower():
                return ActionPlan(
                    thought=f"Element '{target}' not found on current page",
                    actions=[],
                    needs_clarification=True,
                    clarification_question=f"I could not find '{target}' on this page. Could you clarify which button or link you mean?",
                    spoken_summary=f"Could not find {target}."
                )

            matched_index = matched_elements[0].index if matched_elements else None
            return ActionPlan(
                thought=f"Click on {target}",
                actions=[BrowserAction(
                    action=ActionType.CLICK,
                    target_index=matched_index,
                    target_text=target
                )],
                spoken_summary=f"Clicking {target}."
            )

        # 10. Form Submissions
        if cmd in (
            "submit", "submit form", "submit the form", "press submit", "hit submit",
            "send form", "log in", "login", "sign in", "signin"
        ):
            return ActionPlan(
                thought="Submit form",
                actions=[BrowserAction(action=ActionType.SUBMIT)],
                spoken_summary="Submitting form."
            )

        # 11. Clear field
        clear_match = re.match(r"^(?:clear|empty|erase)\s+(?:the\s+)?(?:field\s+|input\s+)?(.+?)(?:\s+field|\s+input)?$", cmd)
        if clear_match and "tab" not in cmd and "history" not in cmd:
            target_field = clear_match.group(1).strip()
            return ActionPlan(
                thought=f"Clear field '{target_field}'",
                actions=[BrowserAction(action=ActionType.CLEAR_FIELD, target_text=target_field)],
                spoken_summary=f"Cleared {target_field}."
            )

        # 12. Check / Uncheck checkboxes
        check_match = re.match(r"^(?:check|tick)\s+(?:the\s+)?(?:box\s+|checkbox\s+)?(.+?)(?:\s+box|\s+checkbox)?$", cmd)
        if check_match and "tab" not in cmd:
            target_cb = check_match.group(1).strip()
            return ActionPlan(
                thought=f"Check checkbox '{target_cb}'",
                actions=[BrowserAction(action=ActionType.CHECK, target_text=target_cb)],
                spoken_summary=f"Checked {target_cb}."
            )

        uncheck_match = re.match(r"^(?:uncheck|untick)\s+(?:the\s+)?(?:box\s+|checkbox\s+)?(.+?)(?:\s+box|\s+checkbox)?$", cmd)
        if uncheck_match:
            target_cb = uncheck_match.group(1).strip()
            return ActionPlan(
                thought=f"Uncheck checkbox '{target_cb}'",
                actions=[BrowserAction(action=ActionType.UNCHECK, target_text=target_cb)],
                spoken_summary=f"Unchecked {target_cb}."
            )

        # 13. Select dropdown: "select X in Y", "choose X from Y", "select option X in Y"
        select_match = re.match(
            r"^(?:select|choose|pick)\s+(?:option\s+)?['\"]?(.+?)['\"]?\s+(?:in|from|under)\s+(?:the\s+)?(.+)$",
            cmd
        )
        if select_match:
            option_val = select_match.group(1).strip()
            field_name = select_match.group(2).strip()
            return ActionPlan(
                thought=f"Select '{option_val}' in {field_name}",
                actions=[BrowserAction(
                    action=ActionType.SELECT_OPTION,
                    target_text=field_name,
                    value=option_val
                )],
                spoken_summary=f"Selected {option_val}."
            )

        # 14. Form Inputs: "fill [in] <field> with <value>", "put <value> in <field>", "type <value> in <field>"
        fill_with_match = re.match(
            r"^(?:fill\s+in|fill|enter|type|put)\s+(?:the\s+)?(.+?)\s+(?:with|as|=)\s+['\"]?(.+?)['\"]?$",
            cmd
        )
        if fill_with_match:
            field_name = fill_with_match.group(1).strip()
            val = fill_with_match.group(2).strip()
            return ActionPlan(
                thought=f"Fill field '{field_name}' with '{val}'",
                actions=[BrowserAction(
                    action=ActionType.TYPE,
                    target_text=field_name,
                    value=val
                )],
                spoken_summary=f"Entered {field_name}."
            )

        # "<field> with <val>" (common in chained form filling e.g. "password with 1234")
        field_with_match = re.match(
            r"^(?:the\s+)?([a-zA-Z0-9_\s\-]+)\s+(?:with|as|=)\s+['\"]?(.+?)['\"]?$",
            cmd
        )
        if field_with_match:
            field_name = field_with_match.group(1).strip()
            val = field_with_match.group(2).strip()
            if field_name not in ("search", "play", "open", "close", "click", "go"):
                return ActionPlan(
                    thought=f"Fill field '{field_name}' with '{val}'",
                    actions=[BrowserAction(
                        action=ActionType.TYPE,
                        target_text=field_name,
                        value=val
                    )],
                    spoken_summary=f"Entered {field_name}."
                )

        # 15. Typing: "type <value> in/into <field>"
        type_in_match = re.match(r"^(?:type|enter|write|put)\s+(?:['\"]?)(.+?)(?:['\"]?)\s+in(?:to)?\s+(?:the\s+)?(.+)$", cmd)
        if type_in_match:
            text_to_type = type_in_match.group(1).strip()
            field_name = type_in_match.group(2).strip()
            return ActionPlan(
                thought=f"Type '{text_to_type}' into {field_name}",
                actions=[BrowserAction(
                    action=ActionType.TYPE,
                    target_text=field_name,
                    value=text_to_type
                )],
                spoken_summary=f"Typed into {field_name}."
            )

        # Simple type without field (types into currently focused field): "type hello world"
        simple_type_match = re.match(r"^(?:type|write)\s+['\"]?(.+?)['\"]?$", cmd)
        if simple_type_match:
            text_to_type = simple_type_match.group(1).strip()
            return ActionPlan(
                thought=f"Type '{text_to_type}' into focused field",
                actions=[BrowserAction(
                    action=ActionType.TYPE,
                    value=text_to_type
                )],
                spoken_summary=f"Typed {text_to_type}."
            )

        # 16. Automation Guard: Check if command has automation intent
        if self.is_automation_intent(cmd):
            return ActionPlan(
                thought=f"Command '{command}' has browser automation intent but could not be resolved deterministically.",
                actions=[],
                needs_clarification=True,
                clarification_question=f"I understood you want to perform a browser action, but could you clarify which element or tab you mean?",
                spoken_summary="Could you clarify what you'd like me to do?"
            )

        # 17. Only purely conversational or generic queries fall back to web search
        return ActionPlan(
            thought=f"Defaulting to web search or navigation for: {cmd}",
            actions=[BrowserAction(action=ActionType.SEARCH_WEB, value=command)],
            spoken_summary=f"Searching for {command}."
        )


_planner_instance: Optional[BrowserPlanner] = None


def get_planner() -> BrowserPlanner:
    global _planner_instance
    if _planner_instance is None:
        _planner_instance = BrowserPlanner()
    return _planner_instance
