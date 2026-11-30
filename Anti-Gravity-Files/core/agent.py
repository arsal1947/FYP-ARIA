"""LangGraph Browser Automation Agent implementing the observe -> plan -> act -> verify loop."""

import asyncio
import logging
from typing import Any, Dict, List, Optional, TypedDict
from langgraph.graph import StateGraph, START, END

from config.settings import get_settings
from core.actions import ActionPlan, ActionType, BrowserAction
from core.action_executor import ActionExecutor
from core.browser import ChromeManager, get_chrome_manager
from core.models import AgentResult, PageSnapshot
from core.page_analyzer import PageAnalyzer, get_page_analyzer
from core.planner import BrowserPlanner, get_planner
from core.safety import SafetyChecker, get_safety_checker

logger = logging.getLogger(__name__)


class AgentState(TypedDict):
    """Execution state passed through the LangGraph agent loop."""
    command: str
    pending_clarification: Optional[Dict[str, Any]]
    snapshot: Optional[PageSnapshot]
    tabs: Optional[List[Any]]
    plan: Optional[ActionPlan]
    action_queue: List[BrowserAction]
    current_action: Optional[BrowserAction]
    action_history: List[Dict[str, Any]]
    step_count: int
    max_steps: int
    needs_clarification: bool
    clarification_question: Optional[str]
    needs_confirmation: bool
    confirmation_prompt: Optional[str]
    result_message: str
    success: bool
    output_data: Optional[Dict[str, Any]]


class BrowserAgent:
    """ARIA Browser Agent built on LangGraph."""

    def __init__(self):
        self.settings = get_settings()
        self.chrome_manager: ChromeManager = get_chrome_manager()
        self.analyzer: PageAnalyzer = get_page_analyzer()
        self.planner: BrowserPlanner = get_planner()
        self.executor: ActionExecutor = ActionExecutor()
        self.safety: SafetyChecker = get_safety_checker()
        self._pending_action: Optional[BrowserAction] = None
        self._pending_clarification: Optional[Dict[str, Any]] = None
        self.graph = self._build_graph()

    def _build_graph(self):
        """Construct the observe -> plan -> safety -> act -> verify StateGraph."""
        builder = StateGraph(AgentState)

        # Nodes
        builder.add_node("observe", self._observe_node)
        builder.add_node("plan", self._plan_node)
        builder.add_node("safety", self._safety_node)
        builder.add_node("act", self._act_node)
        builder.add_node("verify", self._verify_node)
        builder.add_node("respond", self._respond_node)

        # Edges
        builder.add_edge(START, "observe")
        builder.add_edge("observe", "plan")

        # Routing after plan
        builder.add_conditional_edges(
            "plan",
            self._route_after_plan,
            {
                "respond": "respond",
                "safety": "safety"
            }
        )

        # Routing after safety
        builder.add_conditional_edges(
            "safety",
            self._route_after_safety,
            {
                "respond": "respond",
                "act": "act"
            }
        )

        # After act, go to verify
        builder.add_edge("act", "verify")

        # Routing after verify
        builder.add_conditional_edges(
            "verify",
            self._route_after_verify,
            {
                "observe": "observe",
                "respond": "respond"
            }
        )

        builder.add_edge("respond", END)

        return builder.compile()

    # --- NODE IMPLEMENTATIONS ---

    async def _observe_node(self, state: AgentState) -> Dict[str, Any]:
        """Observe: inspect active page and capture DOM/accessibility snapshot and tabs."""
        try:
            page = await self.chrome_manager.get_current_page()
            snapshot = await self.analyzer.get_page_snapshot(page)
            tabs = await self.chrome_manager.list_tabs()
            return {"snapshot": snapshot, "tabs": tabs}
        except Exception as e:
            logger.error(f"Observe step failed: {e}")
            return {"snapshot": PageSnapshot(title="", url=""), "tabs": []}

    async def _plan_node(self, state: AgentState) -> Dict[str, Any]:
        """Plan: synthesize action roadmap from command, current snapshot, and open tabs."""
        # If we already have actions queued from a previous plan, preserve queue
        if state.get("action_queue"):
            return {}

        snapshot = state.get("snapshot") or PageSnapshot(title="", url="")
        tabs = state.get("tabs", [])
        plan = await self.planner.plan(
            command=state["command"],
            snapshot=snapshot,
            action_history=state.get("action_history", []),
            open_tabs=tabs,
            pending_clarification=state.get("pending_clarification")
        )

        if plan.needs_clarification:
            return {
                "plan": plan,
                "needs_clarification": True,
                "clarification_question": plan.clarification_question,
                "result_message": plan.clarification_question or "Could you clarify what you mean?",
                "success": False
            }

        return {
            "plan": plan,
            "action_queue": list(plan.actions),
            "result_message": plan.spoken_summary or "Action completed."
        }

    async def _safety_node(self, state: AgentState) -> Dict[str, Any]:
        """Safety: verify if the next action requires spoken confirmation."""
        queue = state.get("action_queue", [])
        if not queue:
            return {"current_action": None}

        next_action = queue[0]
        url = state["snapshot"].url if state.get("snapshot") else ""
        is_sensitive, prompt = self.safety.is_action_sensitive(next_action, current_url=url)

        if is_sensitive:
            return {
                "needs_confirmation": True,
                "confirmation_prompt": prompt,
                "result_message": prompt or "Please confirm before proceeding.",
                "current_action": next_action
            }

        # Safe to proceed: pop from queue
        action_to_run = queue.pop(0)
        return {
            "current_action": action_to_run,
            "action_queue": queue,
            "needs_confirmation": False
        }

    async def _act_node(self, state: AgentState) -> Dict[str, Any]:
        """Act: execute current action on the live browser."""
        action = state.get("current_action")
        if not action:
            return {}

        page = await self.chrome_manager.get_current_page()
        success, message, data = await self.executor.execute(action, page=page)

        # Update action history
        history = list(state.get("action_history", []))
        history.append({
            "action": action.action.value,
            "target": action.target_index or action.target_text,
            "result": message,
            "success": success
        })

        return {
            "action_history": history,
            "step_count": state.get("step_count", 0) + 1,
            "result_message": message,
            "success": success,
            "output_data": data
        }

    async def _verify_node(self, state: AgentState) -> Dict[str, Any]:
        """Verify: confirm outcome and prepare for next step or completion."""
        # Verification is reflected in success and remaining queue
        return {}

    async def _respond_node(self, state: AgentState) -> Dict[str, Any]:
        """Respond: finalize output message and sanitize for speech."""
        plan = state.get("plan")
        if (
            plan
            and plan.spoken_summary
            and state.get("success", True)
            and not state.get("needs_clarification")
            and not state.get("needs_confirmation")
        ):
            msg = plan.spoken_summary
        else:
            msg = state.get("result_message", "Command completed.")
        sanitized = self.safety.sanitize_for_tts(msg)
        return {"result_message": sanitized}

    # --- CONDITIONAL ROUTERS ---

    def _route_after_plan(self, state: AgentState) -> str:
        if state.get("needs_clarification"):
            return "respond"
        if not state.get("action_queue"):
            return "respond"
        return "safety"

    def _route_after_safety(self, state: AgentState) -> str:
        if state.get("needs_confirmation"):
            return "respond"
        if not state.get("current_action"):
            return "respond"
        return "act"

    def _route_after_verify(self, state: AgentState) -> str:
        # Check if queue has remaining actions and within step bounds
        queue = state.get("action_queue", [])
        step_count = state.get("step_count", 0)
        max_steps = state.get("max_steps", 15)

        if queue and step_count < max_steps:
            return "observe"
        return "respond"

    async def run(self, command: str) -> AgentResult:
        """Run the LangGraph loop for a single user command."""
        clean_cmd = command.strip().lower()

        # Handle pending confirmation for sensitive actions
        if self._pending_action:
            if clean_cmd in ("yes", "y", "confirm", "proceed", "sure", "do it", "continue"):
                action_to_run = self._pending_action
                self._pending_action = None
                page = await self.chrome_manager.get_current_page()
                success, msg, data = await self.executor.execute(action_to_run, page=page)
                return AgentResult(success=success, message=f"Confirmed. {msg}", data=data)
            elif clean_cmd in ("no", "n", "cancel", "stop", "don't", "abort"):
                self._pending_action = None
                return AgentResult(success=True, message="Action cancelled.")
            else:
                return AgentResult(
                    success=False,
                    message="Please answer 'yes' to proceed or 'no' to cancel.",
                    needs_clarification=True,
                    clarification_question="Please say yes to proceed or no to cancel."
                )

        # Handle pending clarification cancellation
        if self._pending_clarification and clean_cmd in ("cancel", "stop", "nevermind", "no", "abort", "quit"):
            self._pending_clarification = None
            return AgentResult(success=True, message="Clarification cancelled.")

        initial_state: AgentState = {
            "command": command,
            "pending_clarification": self._pending_clarification,
            "snapshot": None,
            "tabs": [],
            "plan": None,
            "action_queue": [],
            "current_action": None,
            "action_history": [],
            "step_count": 0,
            "max_steps": self.settings.MAX_STEPS_PER_COMMAND,
            "needs_clarification": False,
            "clarification_question": None,
            "needs_confirmation": False,
            "confirmation_prompt": None,
            "result_message": "",
            "success": True,
            "output_data": None
        }

        final_state = await self.graph.ainvoke(initial_state)

        # Store pending action if confirmation is requested
        if final_state.get("needs_confirmation") and final_state.get("current_action"):
            self._pending_action = final_state["current_action"]

        # Track or clear pending clarification
        if final_state.get("needs_clarification") and (final_state.get("clarification_question") or final_state.get("result_message")):
            self._pending_clarification = {
                "original_command": self._pending_clarification["original_command"] if self._pending_clarification else command,
                "question": final_state.get("clarification_question") or final_state.get("result_message"),
                "url": final_state["snapshot"].url if final_state.get("snapshot") else ""
            }
        elif not final_state.get("needs_confirmation"):
            self._pending_clarification = None

        return AgentResult(
            success=final_state.get("success", True),
            message=final_state.get("result_message", "Done."),
            needs_clarification=final_state.get("needs_clarification", False) or final_state.get("needs_confirmation", False),
            clarification_question=final_state.get("clarification_question") or final_state.get("confirmation_prompt"),
            data=final_state.get("output_data")
        )


_agent_instance: Optional[BrowserAgent] = None


def get_browser_agent() -> BrowserAgent:
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = BrowserAgent()
    return _agent_instance


# ---------------------------------------------------------------------------
# Core Public API (Required by ARIA orchestrator integration)
# ---------------------------------------------------------------------------

async def handle_command(text: str) -> AgentResult:
    """
    Public entry point for ARIA to control the browser with a natural language command.

    Args:
        text: Spoken or typed command from the user (e.g. "open YouTube", "click search").

    Returns:
        AgentResult with success status, spoken-friendly message, clarification flags, and data.
    """
    agent = get_browser_agent()
    return await agent.run(text)
