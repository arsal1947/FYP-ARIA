"""Chrome connection and tab management over Chrome DevTools Protocol (CDP)."""

import asyncio
import logging
import os
import subprocess
import urllib.request
import urllib.error
import json
import re
from typing import List, Optional, Tuple, Union
from playwright.async_api import async_playwright, Browser, BrowserContext, Page, Playwright

from config.settings import get_settings
from core.models import TabInfo

logger = logging.getLogger(__name__)


class ChromeManager:
    """Manages the connection to Google Chrome using CDP and a dedicated profile."""

    def __init__(self):
        self.settings = get_settings()
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._current_page: Optional[Page] = None
        self._is_first_run: bool = False

    @property
    def is_first_run(self) -> bool:
        return self._is_first_run

    def is_cdp_ready(self, timeout: float = 1.0) -> bool:
        """Check if Chrome CDP server is responding on configured port."""
        try:
            url = f"{self.settings.cdp_url}/json/version"
            req = urllib.request.Request(url, headers={"User-Agent": "ARIA-Agent"})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    return "webSocketDebuggerUrl" in data
        except Exception:
            return False
        return False

    async def _launch_chrome(self) -> None:
        """Launch Chrome with remote debugging and dedicated automation profile."""
        chrome_path = self.settings.get_chrome_path()
        automation_dir = self.settings.get_automation_dir()

        if not os.path.exists(chrome_path):
            raise FileNotFoundError(f"Chrome executable not found at: {chrome_path}")

        # Check if first run
        if not os.path.exists(automation_dir) or not os.listdir(automation_dir):
            self._is_first_run = True
            logger.info(f"First-time setup detected for automation profile at: {automation_dir}")

        os.makedirs(automation_dir, exist_ok=True)

        cmd = [
            chrome_path,
            f"--remote-debugging-port={self.settings.CDP_PORT}",
            f"--user-data-dir={automation_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=PrivacySandboxSettings4,SearchEngineChoice",
            "--disable-search-engine-choice-screen",
        ]

        # Use the user's personal Chrome profile if configured
        profile_dir = self.settings.get_profile_dir()
        if profile_dir:
            cmd.append(f"--profile-directory={profile_dir}")

        logger.info(f"Launching Chrome with command: {' '.join(cmd)}")
        # Launch detached without blocking Python
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        )

        # Wait for CDP endpoint to be ready
        max_attempts = 30
        for attempt in range(max_attempts):
            if self.is_cdp_ready(timeout=0.5):
                logger.info("Chrome CDP is ready.")
                return
            await asyncio.sleep(0.5)

        raise TimeoutError(f"Chrome was launched but CDP endpoint at {self.settings.cdp_url} did not respond.")

    def _get_valid_pages(self) -> List[Page]:
        """Return user pages excluding closed, extension background, and internal modal dialogs."""
        if not self._context:
            return []
        valid = []
        for p in self._context.pages:
            if p.is_closed():
                continue
            url = p.url or ""
            # Ignore extension background pages, devtools, and internal privacy dialogs
            if url.startswith(("chrome-extension://", "devtools://")):
                continue
            if "privacy-sandbox-dialog" in url:
                continue
            valid.append(p)
        return valid

    async def connect(self) -> Browser:
        """Connect to Chrome via CDP, launching it if not already listening."""
        if not self.is_cdp_ready():
            logger.info("Chrome remote debugging not active. Launching dedicated instance...")
            await self._launch_chrome()

        if self._playwright is None:
            self._playwright = await async_playwright().start()

        if self._browser is None or not self._browser.is_connected():
            logger.info(f"Connecting to Chrome over CDP at {self.settings.cdp_url}...")
            self._browser = await self._playwright.chromium.connect_over_cdp(
                self.settings.cdp_url
            )

        if not self._browser.contexts:
            raise RuntimeError("Connected to Chrome, but found no active browser contexts.")

        self._context = self._browser.contexts[0]
        return self._browser

    async def get_or_create_page(self, new_tab: bool = True) -> Page:
        """
        Get the active page or open a new tab.
        By requirement: open every new task in a NEW TAB without disturbing existing tabs.
        """
        await self.connect()
        assert self._context is not None

        pages = self._get_valid_pages()

        if new_tab or not pages:
            page = await self._context.new_page()
            self._current_page = page
            # Focus the new tab
            await page.bring_to_front()
            return page

        # If existing tab requested and available
        if self._current_page and not self._current_page.is_closed() and self._current_page in pages:
            await self._current_page.bring_to_front()
            return self._current_page

        self._current_page = pages[-1]
        await self._current_page.bring_to_front()
        return self._current_page

    async def get_current_page(self) -> Page:
        """Return the current active page, creating one if needed."""
        if self._current_page and not self._current_page.is_closed():
            return self._current_page
        return await self.get_or_create_page(new_tab=False)

    async def set_current_page(self, page: Page) -> None:
        self._current_page = page
        await page.bring_to_front()

    async def new_tab(self, url: Optional[str] = None) -> Page:
        """Open a new tab, navigating to specified URL or Chrome new tab page (never leaves about:blank)."""
        await self.connect()
        assert self._context is not None
        page = await self._context.new_page()
        self._current_page = page
        await page.bring_to_front()

        # If a specific URL is requested, navigate to it; otherwise open Chrome new tab
        target_url = url if (url and url != "about:blank") else "chrome://newtab"
        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=10000)
        except Exception:
            try:
                await page.goto("https://www.google.com", wait_until="domcontentloaded", timeout=10000)
            except Exception:
                pass
        return page

    async def close_all_tabs(self, close_browser: bool = False) -> Tuple[bool, str]:
        """Close all open tabs and optionally close the browser."""
        await self.connect()
        assert self._context is not None
        pages = self._get_valid_pages()
        count = len(pages)
        for p in pages:
            try:
                if not p.is_closed():
                    await p.close()
            except Exception:
                pass

        self._current_page = None

        if close_browser:
            try:
                if self._browser and self._browser.is_connected():
                    await self._browser.close()
            except Exception:
                pass
            await self.disconnect()
            return True, "Closed all tabs and closed the browser."

        # Keep a clean new tab open so Chrome remains active
        new_p = await self.new_tab()
        self._current_page = new_p
        return True, f"Closed {count} tabs."

    async def close_tab(self, identifier: Optional[Union[int, str]] = None) -> Tuple[bool, str]:
        """Close a tab by 1-based index, title/URL substring, or current tab."""
        await self.connect()
        assert self._context is not None
        pages = self._get_valid_pages()

        if not pages:
            return False, "No tabs to close."

        raw_str = str(identifier or "").strip().lower()

        # Check if user asked to close all tabs or close browser
        if any(w in raw_str for w in ["all the tabs", "all tabs", "close the browser", "close browser", "everything"]):
            wants_close_browser = "browser" in raw_str or "everything" in raw_str
            return await self.close_all_tabs(close_browser=wants_close_browser)

        target_page = None

        # 1. No identifier or generic 'current'/'this' -> close current tab
        if not identifier or raw_str in ("current", "this", "this tab", "current tab", "the tab", "active", "active tab"):
            target_page = self._current_page if (self._current_page and not self._current_page.is_closed() and self._current_page in pages) else pages[-1]

        # 2. Integer index
        elif isinstance(identifier, int) or (isinstance(identifier, str) and identifier.strip().isdigit()):
            idx = int(str(identifier).strip())
            if 1 <= idx <= len(pages):
                target_page = pages[idx - 1]
            else:
                return False, f"Tab index {idx} out of range (1 to {len(pages)})."

        # 3. Match title or URL substring
        else:
            clean_str = raw_str
            for f in sorted([
                "the tab on which", "the tab where", "the tab with", "on which",
                "tab with", "tab where", "tab on", "is playing", "song is playing",
                "video is playing", "is open", "the youtube tab", "youtube tab",
                "yt tab", "the tab", "a tab", "where that", "where", "that", "which"
            ], key=len, reverse=True):
                clean_str = re.sub(r"\b" + re.escape(f) + r"\b", " ", clean_str)

            # Strip "tabs" and "tab" using word boundaries so "tabs" doesn't become "s"
            clean_str = re.sub(r"\b(?:tabs|tab)\b", " ", clean_str).strip()

            search_terms = [t for t in re.findall(r"\b[a-zA-Z0-9_-]+\b", clean_str) if len(t) > 1 and t not in ("the", "that", "this", "and", "for", "with")]

            # Try exact match on clean_str first
            for page in pages:
                try:
                    title = (await page.title()).lower()
                    url = (page.url or "").lower()
                    if clean_str and (clean_str in title or clean_str in url):
                        target_page = page
                        break
                except Exception:
                    continue

            # Try matching any significant keyword if no exact match
            if not target_page and search_terms:
                for page in pages:
                    try:
                        title = (await page.title()).lower()
                        url = (page.url or "").lower()
                        if any(term in title or term in url for term in search_terms):
                            target_page = page
                            break
                    except Exception:
                        continue

        if not target_page:
            return False, f"Could not find any tab matching '{identifier}' to close."

        try:
            title = await target_page.title()
        except Exception:
            title = "Untitled"

        await target_page.close()

        # Update current page to the last remaining tab if needed
        remaining = self._get_valid_pages()
        if remaining:
            if self._current_page == target_page or self._current_page is None or self._current_page.is_closed():
                self._current_page = remaining[-1]
                await self._current_page.bring_to_front()
        else:
            self._current_page = None

        return True, f"Closed tab: {title or 'Untitled'}"

    async def close_current_tab(self) -> Tuple[bool, str]:
        """Close the currently active tab without disturbing other tabs."""
        return await self.close_tab(None)

    async def list_tabs(self) -> List[TabInfo]:
        """List all open tabs across the automation context."""
        await self.connect()
        assert self._context is not None

        tabs: List[TabInfo] = []
        pages = self._get_valid_pages()

        for idx, page in enumerate(pages, start=1):
            try:
                title = await page.title()
                url = page.url
                is_active = (page == self._current_page)
                tabs.append(TabInfo(
                    index=idx,
                    title=title or "Untitled",
                    url=url,
                    is_active=is_active
                ))
            except Exception:
                continue

        return tabs

    async def switch_tab(self, identifier: Union[int, str]) -> Tuple[bool, str]:
        """
        Switch to tab by 1-based index, title, URL, song name, or media playback state.
        Examples: 2, 'YouTube', 'jhol', 'documentary', 'the tab where song is playing'.
        """
        await self.connect()
        assert self._context is not None
        pages = self._get_valid_pages()

        if not pages:
            return False, "No open tabs."

        # Case 1: Integer index
        if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.strip().isdigit()):
            idx = int(str(identifier).strip())
            if 1 <= idx <= len(pages):
                target_page = pages[idx - 1]
                await self.set_current_page(target_page)
                try:
                    title = await target_page.title()
                except Exception:
                    title = ""
                return True, f"Switched to tab {idx}: {title}"
            return False, f"Tab index {idx} out of range (1 to {len(pages)})."

        target_str = str(identifier).strip().lower()

        # Case 2: Next / previous
        if target_str in ("next", "next tab"):
            curr_idx = pages.index(self._current_page) if self._current_page in pages else 0
            next_page = pages[(curr_idx + 1) % len(pages)]
            await self.set_current_page(next_page)
            try:
                title = await next_page.title()
            except Exception:
                title = ""
            return True, f"Switched to next tab: {title}"

        if target_str in ("previous", "prev", "prev tab", "previous tab"):
            curr_idx = pages.index(self._current_page) if self._current_page in pages else 0
            prev_page = pages[(curr_idx - 1) % len(pages)]
            await self.set_current_page(prev_page)
            try:
                title = await prev_page.title()
            except Exception:
                title = ""
            return True, f"Switched to previous tab: {title}"

        # Case 3: Intelligent tab scoring (song name, documentary, media playing, or topic)
        clean_str = target_str
        for phrase in sorted([
            "the tab on which", "the tab where", "the tab with", "on which",
            "tab with", "tab where", "tab on", "is playing", "song is playing",
            "video is playing", "is open", "the youtube tab", "youtube tab",
            "yt tab", "the tab", "a tab", "where that", "where", "that", "which"
        ], key=len, reverse=True):
            clean_str = re.sub(r"\b" + re.escape(phrase) + r"\b", " ", clean_str)

        # Strip "tabs" and "tab" using word boundaries
        clean_str = re.sub(r"\b(?:tabs|tab)\b", " ", clean_str).strip()

        stopwords = {"the", "that", "this", "and", "for", "with", "on", "in", "of", "to", "a", "an", "is"}
        search_terms = [t for t in re.findall(r"\b[a-zA-Z0-9_-]+\b", clean_str) if len(t) > 1 and t.lower() not in stopwords]
        wants_playing = any(w in target_str for w in ["playing", "song", "music", "audio", "video"])

        scored_pages = []
        for idx, page in enumerate(pages):
            try:
                title = (await page.title()).lower()
                url = (page.url or "").lower()

                is_playing = False
                try:
                    is_playing = bool(await page.evaluate("""() => {
                        const media = document.querySelector('video, audio');
                        return media && !media.paused && media.currentTime > 0;
                    }"""))
                except Exception:
                    is_playing = False

                score = 0

                # Exact title match
                if target_str == title:
                    score += 200
                elif target_str in title or target_str in url:
                    score += 150

                # Match clean query (e.g. 'jhol')
                if clean_str and len(clean_str) > 2:
                    if clean_str in title:
                        score += 120
                    elif clean_str in url:
                        score += 80

                # Match individual search terms (e.g. 'documentary', 'jhol', 'annural')
                for term in search_terms:
                    if term in title:
                        score += 40
                    elif term in url:
                        score += 15

                # Audio / video playing bonus if user mentioned song/playing/music/video
                if wants_playing and is_playing:
                    score += 60

                if score > 0:
                    scored_pages.append((score, idx, page))
            except Exception:
                continue

        if scored_pages:
            scored_pages.sort(key=lambda x: x[0], reverse=True)
            best_page = scored_pages[0][2]
            await self.set_current_page(best_page)
            try:
                p_title = await best_page.title()
            except Exception:
                p_title = ""
            return True, f"Switched to tab: {p_title}"

        # Fallback: if user asked for playing song/video, find any tab with active playback
        if wants_playing:
            for page in pages:
                try:
                    is_playing = bool(await page.evaluate("""() => {
                        const media = document.querySelector('video, audio');
                        return media && !media.paused && media.currentTime > 0;
                    }"""))
                    if is_playing:
                        await self.set_current_page(page)
                        p_title = await page.title()
                        return True, f"Switched to tab playing audio: {p_title}"
                except Exception:
                    continue

        return False, f"Could not find any tab matching '{identifier}'."

    async def disconnect(self) -> None:
        """Disconnect CDP session without killing Chrome."""
        if self._browser and self._browser.is_connected():
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None
        self._context = None
        self._current_page = None


_chrome_manager_instance: Optional[ChromeManager] = None


def get_chrome_manager() -> ChromeManager:
    global _chrome_manager_instance
    if _chrome_manager_instance is None:
        _chrome_manager_instance = ChromeManager()
    return _chrome_manager_instance
