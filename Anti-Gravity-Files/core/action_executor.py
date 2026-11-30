"""Action executor executing structured browser actions via Playwright."""

import asyncio
import logging
import os
import re
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from playwright.async_api import Page, Locator

from core.actions import ActionType, BrowserAction
from core.browser import ChromeManager, get_chrome_manager
from core.page_analyzer import PageAnalyzer, get_page_analyzer
from core.safety import SafetyChecker, get_safety_checker

logger = logging.getLogger(__name__)

# Common cookie banner / consent button selectors
COOKIE_DISMISS_SELECTORS = [
    "button:has-text('Accept all')",
    "button:has-text('I agree')",
    "button:has-text('Accept cookies')",
    "button:has-text('Allow all cookies')",
    "button:has-text('Reject all')",
    "button:has-text('Agree')",
    "button:has-text('Got it')",
    "button:has-text('Stay signed out')",
    "button:has-text('No thanks')",
    "button:has-text('Not now')",
    "button:has-text('Dismiss')",
    "button:has-text('Close')",
    "[aria-label='Stay signed out']",
    "#onetrust-accept-btn-handler",
    ".cc-accept-all",
    "[aria-label='Accept all']",
    "[aria-label='Agree to the use of cookies and other data for the purposes described']",
]


class ActionExecutor:
    """Executes actions on the live browser page with retry logic and error handling."""

    def __init__(self):
        self.chrome_manager: ChromeManager = get_chrome_manager()
        self.analyzer: PageAnalyzer = get_page_analyzer()
        self.safety: SafetyChecker = get_safety_checker()
        self.undo_stack: List[Dict[str, Any]] = []

    async def auto_dismiss_overlays(self, page: Page) -> None:
        """Attempt to dismiss common cookie banners or modal overlays."""
        for selector in COOKIE_DISMISS_SELECTORS:
            try:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=200):
                    await btn.click(timeout=1000)
                    logger.info(f"Dismissed overlay via selector: {selector}")
                    await asyncio.sleep(0.3)
                    break
            except Exception:
                continue

    def _normalize_url(self, target: str) -> str:
        """Smart URL completion for user queries or direct domain names."""
        target = target.strip()
        if target.startswith(("http://", "https://")):
            return target

        # Check if it looks like a domain name
        domain_match = re.match(r"^([a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(/.*)?$", target)
        if domain_match:
            return f"https://{target}"

        # Common service shortcuts
        known_shortcuts = {
            "youtube": "https://www.youtube.com",
            "google": "https://www.google.com",
            "github": "https://www.github.com",
            "reddit": "https://www.reddit.com",
            "gmail": "https://mail.google.com",
            "twitter": "https://twitter.com",
            "x": "https://x.com",
            "wikipedia": "https://www.wikipedia.org",
            "facebook": "https://www.facebook.com",
            "instagram": "https://www.instagram.com",
            "linkedin": "https://www.linkedin.com",
            "whatsapp": "https://web.whatsapp.com",
            "netflix": "https://www.netflix.com",
            "amazon": "https://www.amazon.com",
            "spotify": "https://open.spotify.com",
            "stackoverflow": "https://stackoverflow.com",
            "stack overflow": "https://stackoverflow.com",
            "chatgpt": "https://chatgpt.com",
            "campus x": "https://www.youtube.com/results?search_query=campus+x+channel",
            "campusx": "https://www.youtube.com/results?search_query=campus+x+channel",
            "youtube music": "https://music.youtube.com",
        }
        lower = target.lower().strip()

        # Exact match first
        if lower in known_shortcuts:
            return known_shortcuts[lower]

        # Substring match: check if any distinctive service name (length >= 4) appears as a word
        # (This prevents single letters like 'x' matching inside 'campus x')
        target_words = set(re.split(r'\s+', lower))
        for shortcut, url in known_shortcuts.items():
            if len(shortcut) >= 4 and shortcut in target_words:
                return url

        # Guard: NEVER fall back to Google Search if the target contains automation keywords or ordinals
        automation_phrases = ["first", "second", "third", "fourth", "fifth", "1st", "2nd", "3rd", "4th", "5th", "link", "result", "tab", "button", "page"]
        if any(w in lower for w in automation_phrases):
            logger.warning(f"Prevented automation phrase '{target}' from falling back to Google Search")
            return "https://www.google.com"

        # Fallback to Google search
        return f"https://www.google.com/search?q={urllib.parse.quote(target)}"

    def _normalize_key(self, key_str: str) -> str:
        """Convert key strings to Playwright keyboard identifiers."""
        key = key_str.strip()
        replacements = {
            "ctrl": "Control",
            "control": "Control",
            "cmd": "Meta",
            "command": "Meta",
            "alt": "Alt",
            "shift": "Shift",
            "esc": "Escape",
            "escape": "Escape",
            "return": "Enter",
            "enter": "Enter",
            "tab": "Tab",
            "space": "Space",
            "backspace": "Backspace",
            "delete": "Delete",
            "del": "Delete",
            "up": "ArrowUp",
            "arrowup": "ArrowUp",
            "down": "ArrowDown",
            "arrowdown": "ArrowDown",
            "left": "ArrowLeft",
            "arrowleft": "ArrowLeft",
            "right": "ArrowRight",
            "arrowright": "ArrowRight",
            "home": "Home",
            "end": "End",
            "pageup": "PageUp",
            "pagedown": "PageDown",
        }
        parts = re.split(r"[+-]", key)
        normalized_parts = []
        for p in parts:
            p_clean = p.strip().lower()
            if p_clean in replacements:
                normalized_parts.append(replacements[p_clean])
            elif len(p_clean) == 1:
                normalized_parts.append(p_clean)
            else:
                normalized_parts.append(p.strip().capitalize())
        return "+".join(normalized_parts)

    async def _smart_click(
        self,
        page: Page,
        locator: Locator,
        target_name: str = "element"
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Robust multi-tiered click execution:
        1. Pre-extract href (if element or its parent/child is an anchor).
        2. Attempt standard scroll + click (timeout 2000ms).
        3. On failure, attempt force click (bypasses visibility/hit-test checks).
        4. On failure, execute direct JavaScript click (.click() & dispatchEvent).
        5. If target is a link (or child of link) and hasn't navigated, directly goto href.
        6. Recognize DOM detachment / execution context destruction as navigation success.
        """
        initial_url = page.url or ""
        target_href: Optional[str] = None
        try:
            target_href = await locator.get_attribute("href")
            if not target_href:
                ancestor = locator.locator("xpath=ancestor-or-self::a[@href]").first
                if await ancestor.count() > 0:
                    target_href = await ancestor.get_attribute("href")
            if not target_href:
                descendant = locator.locator("a[@href]").first
                if await descendant.count() > 0:
                    target_href = await descendant.get_attribute("href")
        except Exception:
            pass

        # Try scrolling into view
        try:
            await locator.scroll_into_view_if_needed(timeout=1500)
        except Exception:
            pass

        clicked = False

        # Tier 1: Standard click
        try:
            await locator.click(timeout=2000)
            clicked = True
        except Exception as e:
            err = str(e).lower()
            if any(term in err for term in ["detached", "context was destroyed", "navigated to", "target closed"]):
                clicked = True
            else:
                logger.info(f"Standard click failed for '{target_name}' ({e}); trying force click.")

        # Tier 2: Force click (bypasses visibility, bounding box, hit-test)
        if not clicked:
            try:
                await locator.click(force=True, timeout=1500)
                clicked = True
            except Exception as e:
                err = str(e).lower()
                if any(term in err for term in ["detached", "context was destroyed", "navigated to", "target closed"]):
                    clicked = True
                else:
                    logger.info(f"Force click failed for '{target_name}' ({e}); trying JavaScript click.")

        # Tier 3: JavaScript direct click (bypasses viewport & style issues)
        if not clicked:
            try:
                js_click = """
                el => {
                    if (!el) return false;
                    el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'center' });
                    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
                    el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
                    el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
                    if (typeof el.click === 'function') {
                        el.click();
                    }
                    return true;
                }
                """
                await locator.evaluate(js_click)
                clicked = True
            except Exception as e:
                err = str(e).lower()
                if any(term in err for term in ["detached", "context was destroyed", "navigated to", "target closed"]):
                    clicked = True
                else:
                    logger.info(f"JS click failed for '{target_name}' ({e}); checking href navigation fallback.")

        # Tier 4: Direct href navigation fallback
        await asyncio.sleep(0.6)
        curr_url = page.url or ""
        if curr_url == initial_url and target_href:
            clean_href = target_href.strip()
            if clean_href and not clean_href.startswith(("#", "javascript:")):
                full_url = urllib.parse.urljoin(initial_url, clean_href)
                if full_url != initial_url:
                    try:
                        logger.info(f"Directly navigating to target href fallback: {full_url}")
                        await page.goto(full_url, wait_until="domcontentloaded", timeout=15000)
                        await self.auto_dismiss_overlays(page)
                        title = await page.title()
                        return True, f"Opened {title or target_name}.", {"url": page.url, "title": title}
                    except Exception as nav_e:
                        logger.warning(f"Href fallback navigation failed: {nav_e}")

        # Check navigation outcome
        curr_url = page.url or ""
        if curr_url and curr_url != initial_url:
            try:
                title = await page.title()
            except Exception:
                title = ""
            return True, f"Opened {title or target_name}.", {"url": curr_url, "title": title}

        if clicked:
            return True, f"Clicked {target_name}.", None

        return False, f"Could not click {target_name}.", None

    async def execute(self, action: BrowserAction, page: Optional[Page] = None) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Execute a single BrowserAction.
        Returns: (success: bool, spoken_message: str, data: Optional[dict])
        """
        if page is None or page.is_closed():
            page = await self.chrome_manager.get_current_page()

        initial_url = page.url or ""
        self.safety.log_action(action.action.value, f"target={action.target_index or action.target_text} val={action.value}")

        # Retries for interactive actions
        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                return await self._execute_internal(action, page)
            except Exception as e:
                err_str = str(e).lower()
                # Check if navigation already succeeded despite detachment/context destruction
                curr_url = page.url or ""
                if (curr_url and curr_url != initial_url) or any(term in err_str for term in ["detached from the dom", "execution context was destroyed", "navigated to"]):
                    try:
                        title = await page.title()
                    except Exception:
                        title = ""
                    logger.info(f"Action triggered successful navigation to {curr_url}")
                    return True, f"Opened {title or action.target_text or 'page'}.", {"url": curr_url, "title": title}

                logger.warning(f"Attempt {attempt + 1} for {action.action} failed: {e}")
                if attempt < max_retries:
                    await self.auto_dismiss_overlays(page)
                    await asyncio.sleep(0.5)
                else:
                    return False, f"Failed to execute {action.action.value}: {str(e)}", None

        return False, "Execution failed.", None

    async def _find_youtube_channel_result(self, page: Page, target_text: str) -> Optional[Locator]:
        """Find a YouTube channel link in search results."""
        try:
            await page.wait_for_selector("ytd-channel-renderer, ytd-video-renderer", timeout=3000)
        except Exception:
            pass

        channel_selectors = [
            "ytd-channel-renderer #main-link",
            "ytd-channel-renderer #channel-title",
            "ytd-channel-renderer a#avatar-section",
            "ytd-channel-renderer a",
            "a#channel-title",
        ]
        for selector in channel_selectors:
            try:
                loc = page.locator(selector).first
                if await loc.is_visible(timeout=1500):
                    logger.info(f"Found YouTube channel result via selector: {selector}")
                    return loc
            except Exception:
                continue

        # Fallback: search within channel renderer by text
        clean_name = re.sub(r"\s*(?:youtube|yt)?\s*channel\s*", "", target_text, flags=re.IGNORECASE).strip()
        if clean_name:
            try:
                loc = page.locator("ytd-channel-renderer").filter(has_text=re.compile(re.escape(clean_name), re.IGNORECASE))
                if await loc.count() > 0:
                    link = loc.locator("a").first
                    if await link.is_visible(timeout=1500):
                        return link
            except Exception:
                pass

        # Fallback to first video/link
        return await self._find_youtube_video_result(page, "first")

    async def _find_youtube_video_result(self, page: Page, target_text: str) -> Optional[Locator]:
        """Find a YouTube video result by ordinal position (e.g. 'first video result')."""
        # Parse ordinal from target_text
        ordinal_map = {
            "first": 0, "1st": 0, "second": 1, "2nd": 1,
            "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
            "fifth": 4, "5th": 4,
        }
        target_lower = target_text.lower()
        index = 0  # Default to first
        for word, idx in ordinal_map.items():
            if word in target_lower:
                index = idx
                break

        # Wait briefly for video renderers to attach
        try:
            await page.wait_for_selector("ytd-video-renderer, a#video-title", timeout=3000)
        except Exception:
            pass

        # YouTube video result selectors (title links within video renderers)
        yt_selectors = [
            "ytd-video-renderer h3 a#video-title",       # Standard search results
            "ytd-video-renderer a#video-title",           # Alternative
            "ytd-rich-item-renderer h3 a",                # Home page grid
            "a#video-title",                              # Generic fallback
        ]

        for selector in yt_selectors:
            try:
                locator = page.locator(selector)
                count = await locator.count()
                if count > index:
                    target = locator.nth(index)
                    if await target.is_visible(timeout=2000):
                        logger.info(f"Found YouTube video result at index {index} via selector: {selector}")
                        return target
            except Exception:
                continue

        return None

    async def _find_search_result(self, page: Page, target_text: str, ordinal_index: Optional[int] = None) -> Optional[Locator]:
        """Find an organic search result link on Google, Bing, DuckDuckGo, etc. by ordinal position."""
        ordinal_map = {
            "first": 0, "1st": 0, "1": 0, "one": 0,
            "second": 1, "2nd": 1, "2": 1, "two": 1,
            "third": 2, "3rd": 2, "3": 2, "three": 2,
            "fourth": 3, "4th": 3, "4": 3, "four": 3,
            "fifth": 4, "5th": 4, "5": 4, "five": 4,
            "sixth": 5, "6th": 5, "6": 5,
            "seventh": 6, "7th": 6, "7": 6,
            "eighth": 7, "8th": 7, "8": 7,
            "ninth": 8, "9th": 8, "9": 8,
            "tenth": 9, "10th": 9, "10": 9,
        }
        index = ordinal_index if ordinal_index is not None else 0
        if target_text and ordinal_index is None:
            target_lower = target_text.lower()
            num_match = re.search(r"\b(?:result|link|item|website)\s+(\d+)\b", target_lower)
            if num_match:
                index = max(0, int(num_match.group(1)) - 1)
            else:
                for word, idx in ordinal_map.items():
                    if re.search(r"\b" + re.escape(word) + r"\b", target_lower):
                        index = idx
                        break

        current_url = page.url or ""

        # 1. Google Search
        if "google." in current_url:
            locators = [
                page.locator("#search a:has(h3), #rso a:has(h3), [data-sokoban-container] a:has(h3), div.g a:has(h3)"),
                page.locator("a:has(h3)"),
                page.locator("#search a[href], #rso a[href]"),
            ]
            for loc in locators:
                count = await loc.count()
                if count > 0:
                    valid_items = []
                    for i in range(count):
                        item = loc.nth(i)
                        try:
                            href = await item.get_attribute("href")
                            if href and href.startswith("http") and "google.com" not in href and "googleusercontent.com" not in href:
                                if await item.is_visible(timeout=500):
                                    valid_items.append(item)
                        except Exception:
                            continue
                    if len(valid_items) > index:
                        logger.info(f"Found Google search result #{index+1}")
                        return valid_items[index]

        # 2. Bing Search
        elif "bing." in current_url:
            locators = [
                page.locator("#b_results li.b_algo h2 a"),
                page.locator("#b_results a:has(h2)"),
                page.locator("a:has(h2)"),
            ]
            for loc in locators:
                count = await loc.count()
                if count > index:
                    target = loc.nth(index)
                    if await target.is_visible(timeout=1000):
                        return target

        # 3. DuckDuckGo
        elif "duckduckgo." in current_url:
            locators = [
                page.locator("[data-testid='result-title-a']"),
                page.locator("article h2 a"),
            ]
            for loc in locators:
                count = await loc.count()
                if count > index:
                    target = loc.nth(index)
                    if await target.is_visible(timeout=1000):
                        return target

        # 4. Generic fallback: if on any page with search results or headings inside links
        generic_loc = page.locator("a:has(h3), a:has(h2)")
        count = await generic_loc.count()
        if count > index:
            target = generic_loc.nth(index)
            if await target.is_visible(timeout=1000):
                return target

        return None

    async def _find_ordinal_link(self, page: Page, target_text: str, ordinal_index: Optional[int] = None) -> Optional[Locator]:
        """Find the Nth visible content link on any web page."""
        ordinal_map = {
            "first": 0, "1st": 0, "1": 0, "one": 0,
            "second": 1, "2nd": 1, "2": 1, "two": 1,
            "third": 2, "3rd": 2, "3": 2, "three": 2,
            "fourth": 3, "4th": 3, "4": 3, "four": 3,
            "fifth": 4, "5th": 4, "5": 4, "five": 4,
        }
        index = ordinal_index if ordinal_index is not None else 0
        if target_text and ordinal_index is None:
            target_lower = target_text.lower()
            num_match = re.search(r"\b(?:result|link|item|website)\s+(\d+)\b", target_lower)
            if num_match:
                index = max(0, int(num_match.group(1)) - 1)
            else:
                for word, idx in ordinal_map.items():
                    if re.search(r"\b" + re.escape(word) + r"\b", target_lower):
                        index = idx
                        break

        selectors = [
            "main a[href]:not([href^='#']):not([href^='javascript:'])",
            "article a[href]:not([href^='#']):not([href^='javascript:'])",
            "#content a[href]:not([href^='#']):not([href^='javascript:'])",
            "body a[href]:not([href^='#']):not([href^='javascript:'])",
        ]
        for sel in selectors:
            loc = page.locator(sel)
            count = await loc.count()
            if count > 0:
                visible_links = []
                for i in range(count):
                    item = loc.nth(i)
                    try:
                        if await item.is_visible(timeout=300):
                            text = (await item.inner_text()).strip()
                            if text:
                                visible_links.append(item)
                    except Exception:
                        continue
                if len(visible_links) > index:
                    return visible_links[index]
        return None

    async def _execute_internal(self, action: BrowserAction, page: Page) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        act = action.action

        # --- 1. NAVIGATION ---
        if act == ActionType.NAVIGATE:
            target = action.value or action.target_text or ""
            if not target:
                return False, "No URL or website provided.", None

            clean_target = target.lower().strip()
            # Guard against accidental navigation with ordinal requests
            if any(term in clean_target for term in ["first link", "first result", "the first", "1st link", "1st result", "second link", "2nd result", "link 1", "result 1", "first website"]):
                logger.info(f"Redirecting NAVIGATE with ordinal target '{target}' to CLICK search result")
                click_loc = await self._find_search_result(page, clean_target)
                if not click_loc:
                    click_loc = await self._find_ordinal_link(page, clean_target)
                if click_loc:
                    return await self._smart_click(page, click_loc, clean_target)

            url = self._normalize_url(target)
            old_url = page.url
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await self.auto_dismiss_overlays(page)
            title = await page.title()
            self.undo_stack.append({"type": "navigate", "page": page, "url": old_url})
            return True, f"Navigated to {title or target}.", {"title": title, "url": page.url}

        if act == ActionType.SEARCH_WEB:
            query = action.value or action.target_text or ""
            if not query:
                return False, "No search query provided.", None
            url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await self.auto_dismiss_overlays(page)
            return True, f"Searching for {query}.", {"url": page.url}

        if act == ActionType.GO_BACK:
            await page.go_back(wait_until="domcontentloaded", timeout=10000)
            return True, "Went back to previous page.", {"title": await page.title()}

        if act == ActionType.GO_FORWARD:
            await page.go_forward(wait_until="domcontentloaded", timeout=10000)
            return True, "Went forward to next page.", {"title": await page.title()}

        if act == ActionType.RELOAD:
            await page.reload(wait_until="domcontentloaded", timeout=15000)
            return True, "Page reloaded.", None

        # --- 2. TAB MANAGEMENT ---
        if act == ActionType.NEW_TAB:
            url = action.value if (action.value and action.value not in ("chrome://newtab", "about:blank")) else None
            new_p = await self.chrome_manager.new_tab(url)
            self.undo_stack.append({"type": "tab_created", "page": new_p})
            title = ""
            if url:
                try:
                    title = await new_p.title()
                except Exception:
                    title = ""
            return True, f"Opened new tab{': ' + title if title else '.'}", None

        if act == ActionType.CLOSE_TAB:
            identifier = action.tab_identifier or action.value or action.target_text
            success, msg = await self.chrome_manager.close_tab(identifier)
            return success, msg, None

        if act == ActionType.CLOSE_ALL_TABS:
            success, msg = await self.chrome_manager.close_all_tabs(close_browser=False)
            return success, msg, None

        if act == ActionType.CLOSE_BROWSER:
            success, msg = await self.chrome_manager.close_all_tabs(close_browser=True)
            return success, msg, None

        if act == ActionType.SWITCH_TAB:
            identifier = action.tab_identifier or action.value or action.target_text or 1
            success, msg = await self.chrome_manager.switch_tab(identifier)
            return success, msg, None

        if act == ActionType.LIST_TABS:
            tabs = await self.chrome_manager.list_tabs()
            if not tabs:
                return True, "There are no open tabs.", {"tabs": []}
            summary = ", ".join([f"Tab {t.index}: {t.title[:30]}" for t in tabs])
            return True, f"You have {len(tabs)} tabs open: {summary}.", {"tabs": [t.model_dump() for t in tabs]}

        # --- 3. MOUSE ACTIONS ---
        if act in (ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.RIGHT_CLICK, ActionType.HOVER):
            await self.auto_dismiss_overlays(page)

            locator = None
            text = (action.target_text or "").lower()
            val = (action.value or "").lower()

            # Check if this is an ordinal / search result request
            is_ordinal = any(w in text or w in val for w in [
                "first", "1st", "second", "2nd", "third", "3rd", "fourth", "4th", "fifth", "5th",
                "result", "link", "website"
            ])
            is_search_page = any(eng in (page.url or "").lower() for eng in ["google.", "bing.", "duckduckgo."])

            # Special handling: clicking channel results on YouTube
            if action.target_text and "channel" in text and "youtube.com" in (page.url or ""):
                locator = await self._find_youtube_channel_result(page, action.target_text)

            # Special handling: clicking video results on YouTube
            elif action.target_text and ("video result" in text or "video" in text) and "youtube.com" in (page.url or ""):
                locator = await self._find_youtube_video_result(page, action.target_text)

            # Search result clicking (Google, Bing, DuckDuckGo, etc.)
            elif is_ordinal or is_search_page:
                ord_idx = int(action.value) - 1 if (action.value and action.value.isdigit()) else None
                locator = await self._find_search_result(page, action.target_text or "", ordinal_index=ord_idx)
                if not locator and is_ordinal:
                    locator = await self._find_ordinal_link(page, action.target_text or "", ordinal_index=ord_idx)

            if not locator:
                locator = await self.analyzer.find_locator(
                    page,
                    target_index=action.target_index,
                    target_text=action.target_text
                )
            if not locator:
                return False, f"Could not find element {action.target_index or action.target_text}.", None

            target_name = action.target_text or (f"element {action.target_index}" if action.target_index else "element")

            if act == ActionType.CLICK:
                return await self._smart_click(page, locator, target_name)
            elif act == ActionType.DOUBLE_CLICK:
                try:
                    await locator.scroll_into_view_if_needed(timeout=1500)
                except Exception:
                    pass
                try:
                    await locator.dblclick(timeout=3000)
                except Exception:
                    await locator.dblclick(force=True, timeout=1500)
                return True, f"Double clicked {target_name}.", None
            elif act == ActionType.RIGHT_CLICK:
                try:
                    await locator.scroll_into_view_if_needed(timeout=1500)
                except Exception:
                    pass
                try:
                    await locator.click(button="right", timeout=3000)
                except Exception:
                    await locator.click(button="right", force=True, timeout=1500)
                return True, f"Right clicked {target_name}.", None
            elif act == ActionType.HOVER:
                try:
                    await locator.scroll_into_view_if_needed(timeout=1500)
                except Exception:
                    pass
                try:
                    await locator.hover(timeout=3000)
                except Exception:
                    await locator.hover(force=True, timeout=1500)
                return True, f"Hovered over {target_name}.", None

        # --- 4. KEYBOARD ACTIONS ---
        if act == ActionType.TYPE:
            text_to_type = action.value or ""
            await self.auto_dismiss_overlays(page)

            locator = await self.analyzer.find_input_locator(
                page,
                target_index=action.target_index,
                target_text=action.target_text
            )

            if locator:
                try:
                    await locator.scroll_into_view_if_needed(timeout=2000)
                except Exception:
                    pass

                try:
                    await locator.click(timeout=2000)
                except Exception:
                    # Try force click if dialog overlay is present
                    try:
                        await locator.click(force=True, timeout=1000)
                    except Exception:
                        pass

                try:
                    await locator.fill(text_to_type, timeout=5000)
                except Exception:
                    # Fallback to keyboard typing
                    await page.keyboard.type(text_to_type, delay=20)
            else:
                # Type into currently focused element
                await page.keyboard.type(text_to_type, delay=20)

            return True, f"Typed text into {action.target_text or 'input'}.", None

        if act == ActionType.PRESS_KEY:
            key_combo = self._normalize_key(action.value or "Enter")
            await page.keyboard.press(key_combo)
            await asyncio.sleep(0.5)
            return True, f"Pressed {key_combo}.", None

        if act == ActionType.CLEAR_FIELD:
            locator = await self.analyzer.find_locator(
                page,
                target_index=action.target_index,
                target_text=action.target_text
            )
            if locator:
                await locator.fill("")
            else:
                await page.keyboard.press("Control+a")
                await page.keyboard.press("Backspace")
            return True, "Cleared field.", None

        if act == ActionType.SELECT_ALL:
            await page.keyboard.press("Control+a")
            return True, "Selected all.", None

        if act == ActionType.COPY:
            await page.keyboard.press("Control+c")
            return True, "Copied to clipboard.", None

        if act == ActionType.PASTE:
            await page.keyboard.press("Control+v")
            return True, "Pasted from clipboard.", None

        # --- 5. SCROLLING ---
        if act == ActionType.SCROLL:
            direction = (action.direction or "down").lower()
            amount = action.amount or 500

            if direction in ("down", "page_down"):
                delta = amount if direction == "down" else 800
                await page.mouse.wheel(0, delta)
                return True, "Scrolled down.", None
            elif direction in ("up", "page_up"):
                delta = -amount if direction == "up" else -800
                await page.mouse.wheel(0, delta)
                return True, "Scrolled up.", None
            elif direction == "top":
                await page.evaluate("window.scrollTo(0, 0)")
                return True, "Scrolled to top.", None
            elif direction == "bottom":
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                return True, "Scrolled to bottom.", None

            await page.mouse.wheel(0, 500)
            return True, "Scrolled page.", None

        if act == ActionType.SCROLL_TO_TEXT:
            target_text = action.target_text or action.value or ""
            if not target_text:
                return False, "No text specified to scroll to.", None
            loc = page.get_by_text(target_text, exact=False).first
            if await loc.count() > 0:
                await loc.scroll_into_view_if_needed(timeout=4000)
                return True, f"Scrolled to '{target_text}'.", None
            return False, f"Could not find '{target_text}' on page.", None

        # --- 6. FORM CONTROLS ---
        if act == ActionType.SELECT_OPTION:
            locator = await self.analyzer.find_locator(
                page,
                target_index=action.target_index,
                target_text=action.target_text
            )
            if not locator:
                return False, f"Could not find select dropdown {action.target_text or ''}.", None
            option_val = action.value or ""
            try:
                await locator.select_option(label=option_val, timeout=3000)
            except Exception:
                try:
                    await locator.select_option(value=option_val, timeout=2000)
                except Exception:
                    await locator.select_option(index=0, timeout=1000)
            return True, f"Selected option '{option_val}'.", None

        if act in (ActionType.CHECK, ActionType.UNCHECK):
            locator = await self.analyzer.find_locator(
                page,
                target_index=action.target_index,
                target_text=action.target_text
            )
            if not locator:
                return False, f"Could not find checkbox {action.target_text or ''}.", None
            if act == ActionType.CHECK:
                await locator.check(timeout=3000)
                return True, f"Checked {action.target_text or 'box'}.", None
            else:
                await locator.uncheck(timeout=3000)
                return True, f"Unchecked {action.target_text or 'box'}.", None

        if act == ActionType.SUBMIT:
            locator = None
            if action.target_text or action.target_index:
                locator = await self.analyzer.find_locator(
                    page,
                    target_index=action.target_index,
                    target_text=action.target_text
                )
            if not locator:
                try:
                    loc = page.locator("button[type='submit'], input[type='submit'], button:has-text('Submit'), button:has-text('Log in'), button:has-text('Sign in')").first
                    if await loc.count() > 0 and await loc.is_visible(timeout=1500):
                        locator = loc
                except Exception:
                    pass
            if locator:
                await locator.click(timeout=3000)
                return True, f"Submitted form via {action.target_text or 'submit button'}.", None
            else:
                await page.keyboard.press("Enter")
                return True, "Submitted form (pressed Enter).", None

        # --- 7. READING PAGE ---
        if act == ActionType.READ_TITLE:
            title = await page.title()
            return True, f"The page title is: {title}.", {"title": title}

        if act == ActionType.READ_TEXT:
            snapshot = await self.analyzer.get_page_snapshot(page)
            preview = snapshot.text_content[:400].strip()
            return True, f"The page text says: {preview}", {"text": snapshot.text_content}

        if act == ActionType.READ_RESULTS:
            # Extract search result titles and snippets
            results_js = """
            () => {
                const items = Array.from(document.querySelectorAll('h3, .g h3, [data-sokoban-container] h3'));
                return items.slice(0, 5).map(h => h.innerText).filter(t => t.length > 0);
            }
            """
            results = await page.evaluate(results_js)
            if not results:
                return True, "No search results found on this page.", {"results": []}
            res_str = ". ".join([f"Result {i+1}: {r}" for i, r in enumerate(results)])
            return True, f"First search results: {res_str}.", {"results": results}

        # --- 8. MEDIA CONTROLS ---
        if act == ActionType.MEDIA_CONTROL:
            cmd = (action.media_command or action.value or "play").lower()
            media_js = f"""
            () => {{
                const media = document.querySelector('video, audio');
                if (!media) return 'No media found';
                if ('{cmd}' === 'play') {{ media.play(); return 'Playing media'; }}
                if ('{cmd}' === 'pause') {{ media.pause(); return 'Paused media'; }}
                if ('{cmd}' === 'mute') {{ media.muted = true; return 'Muted media'; }}
                if ('{cmd}' === 'unmute') {{ media.muted = false; return 'Unmuted media'; }}
                if ('{cmd}' === 'fullscreen') {{
                    if (media.requestFullscreen) media.requestFullscreen();
                    return 'Entered fullscreen';
                }}
                if ('{cmd}' === 'seek') {{
                    media.currentTime += {action.amount or 10};
                    return 'Seeked media';
                }}
                return 'Unknown media command';
            }}
            """
            res = await page.evaluate(media_js)
            return True, res, None

        # --- 9. SCREENSHOTS & DOWNLOADS ---
        if act == ActionType.SCREENSHOT:
            downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
            os.makedirs(downloads_dir, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"aria_screenshot_{timestamp}.png"
            path = os.path.join(downloads_dir, filename)
            await page.screenshot(path=path)
            return True, f"Screenshot saved to Downloads as {filename}.", {"path": path}

        # --- 10. WAIT ---
        if act == ActionType.WAIT:
            sec = action.amount or 2
            await asyncio.sleep(sec)
            return True, f"Waited {sec} seconds.", None

        return True, "Action completed.", None

    async def undo_last_action(self) -> Tuple[bool, str]:
        """Undo the most recent reversible action."""
        if not self.undo_stack:
            return False, "Nothing to undo."

        last = self.undo_stack.pop()
        action_type = last.get("type")

        if action_type == "tab_created":
            page = last.get("page")
            if page and not page.is_closed():
                await page.close()
                return True, "Undid opening the tab."
        elif action_type == "navigate":
            page = last.get("page")
            url = last.get("url")
            if page and not page.is_closed() and url:
                await page.goto(url)
                return True, f"Returned to {url}."

        return False, "Previous action could not be automatically reversed."
