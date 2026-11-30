"""Page state analyzer extracting compact accessibility snapshots and numbered interactive elements."""

import base64
import logging
import re
from typing import List, Optional, Tuple
from playwright.async_api import Page, Locator

from core.models import Element, PageSnapshot

logger = logging.getLogger(__name__)


# JavaScript snippet to identify, index, and tag interactive elements in the DOM
EXTRACT_INTERACTIVE_ELEMENTS_JS = """
() => {
    // Clear any previous ARIA tagging
    document.querySelectorAll('[data-aria-id]').forEach(el => el.removeAttribute('data-aria-id'));

    const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const rect = el.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0 && rect.bottom >= 0 && rect.right >= 0) return true;
        // Fallback for inline elements wrapping floated or positioned children (e.g. <a><g style="float:left">...</g></a>)
        if ((el.innerText || el.textContent || '').trim().length > 0) {
            for (const child of el.children) {
                const cr = child.getBoundingClientRect();
                if (cr.width > 0 && cr.height > 0 && cr.bottom >= 0 && cr.right >= 0) return true;
            }
            const rects = el.getClientRects();
            for (let i = 0; i < rects.length; i++) {
                if (rects[i].width > 0 && rects[i].height > 0) return true;
            }
        }
        return false;
    };

    const selector = [
        'a[href]',
        'button',
        'input',
        'textarea',
        'select',
        '[role="button"]',
        '[role="link"]',
        '[role="checkbox"]',
        '[role="radio"]',
        '[role="tab"]',
        '[role="menuitem"]',
        '[role="searchbox"]',
        '[role="combobox"]',
        '[role="switch"]',
        '[contenteditable="true"]',
        '[tabindex]:not([tabindex="-1"])'
    ].join(',');

    const elements = Array.from(document.querySelectorAll(selector));
    const uniqueElements = [];
    const seen = new Set();

    let index = 1;
    for (const el of elements) {
        if (seen.has(el) || !isVisible(el)) continue;
        seen.add(el);

        // Tag the element directly in the live DOM
        el.setAttribute('data-aria-id', index.toString());

        const role = el.getAttribute('role') || el.tagName.toLowerCase();
        let name = el.getAttribute('aria-label') || el.getAttribute('title') || '';
        if (!name && el.labels && el.labels.length > 0) {
            name = el.labels[0].innerText || '';
        }

        let text = (el.innerText || el.value || el.placeholder || '').trim();
        text = text.replace(/\\s+/g, ' ').slice(0, 80);

        const placeholder = el.getAttribute('placeholder') || null;
        const ariaLabel = el.getAttribute('aria-label') || null;

        uniqueElements.push({
            index: index,
            role: role,
            name: name.slice(0, 60),
            text: text,
            aria_label: ariaLabel,
            placeholder: placeholder,
            is_visible: true,
            css_hint: el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
        });

        index++;
        if (index > 100) break; // Keep payload compact (up to 100 key interactive elements)
    }

    return uniqueElements;
}
"""

EXTRACT_VISIBLE_TEXT_JS = """
() => {
    // Extract readable body text up to 3000 chars
    const bodyText = document.body ? document.body.innerText : '';
    return bodyText.replace(/\\s+/g, ' ').slice(0, 3000).trim();
}
"""


class PageAnalyzer:
    """Analyzes a Playwright Page to produce compact snapshots for LLM planning."""

    async def get_page_snapshot(self, page: Page) -> PageSnapshot:
        """Capture title, URL, numbered interactive elements, and visible text."""
        if not page:
            return PageSnapshot(title="", url="")

        try:
            if page.is_closed():
                return PageSnapshot(title="", url="")
        except Exception:
            return PageSnapshot(title="", url="")

        try:
            url = page.url or ""
        except Exception:
            url = ""

        try:
            title = await page.title()
        except Exception:
            title = ""

        # Skip JS extraction on internal or blank pages where Chromium disallows it
        if not url or url.startswith(("chrome://", "chrome-extension://", "edge://", "about:", "devtools://")):
            return PageSnapshot(
                title=title,
                url=url,
                interactive_elements=[],
                text_content="",
                aria_tree=""
            )

        # Extract tagged elements
        try:
            raw_elements = await page.evaluate(EXTRACT_INTERACTIVE_ELEMENTS_JS)
            interactive_elements = [Element(**item) for item in raw_elements]
        except Exception as e:
            logger.debug(f"Failed to extract interactive elements via JS: {e}")
            interactive_elements = []

        # Extract page text
        try:
            text_content = await page.evaluate(EXTRACT_VISIBLE_TEXT_JS)
        except Exception:
            text_content = ""

        # Extract Playwright native ARIA snapshot if supported
        aria_tree = ""
        try:
            if hasattr(page, "aria_snapshot"):
                aria_tree = await page.aria_snapshot()
        except Exception:
            pass

        return PageSnapshot(
            title=title,
            url=url,
            interactive_elements=interactive_elements,
            text_content=text_content,
            aria_tree=aria_tree
        )

    async def find_locator(
        self,
        page: Page,
        target_index: Optional[int] = None,
        target_text: Optional[str] = None,
        role: Optional[str] = None
    ) -> Optional[Locator]:
        """
        Locate element using index first (exact data-aria-id match),
        then fall back to Playwright role/text/label/placeholder locators.
        """
        # 1. Direct index match
        if target_index is not None and target_index > 0:
            locator = page.locator(f"[data-aria-id='{target_index}']")
            if await locator.count() > 0:
                return locator.first

        if not target_text:
            return None

        clean_text = target_text.strip()

        # 2. Try role with accessible name
        if role:
            try:
                loc = page.get_by_role(role, name=clean_text, exact=False)
                if await loc.count() > 0:
                    return loc.first
            except Exception:
                pass

        # 3. Try standard roles (button, link, textbox, combobox, checkbox) with target_text
        for test_role in ["button", "link", "textbox", "searchbox", "combobox", "checkbox", "menuitem", "tab"]:
            try:
                loc = page.get_by_role(test_role, name=clean_text, exact=False)
                if await loc.count() > 0:
                    return loc.first
            except Exception:
                pass

        # 4. Try get_by_label
        try:
            loc = page.get_by_label(clean_text, exact=False)
            if await loc.count() > 0:
                return loc.first
        except Exception:
            pass

        # 5. Try get_by_placeholder
        try:
            loc = page.get_by_placeholder(clean_text, exact=False)
            if await loc.count() > 0:
                return loc.first
        except Exception:
            pass

        # 6. Check select / dropdown elements specifically
        try:
            sel = page.locator(f"select[name*='{clean_text}' i], select[id*='{clean_text}' i], select[aria-label*='{clean_text}' i]").first
            if await sel.count() > 0:
                return sel
        except Exception:
            pass

        # 7. Check checkboxes specifically
        try:
            cb = page.locator(f"input[type='checkbox'][name*='{clean_text}' i], input[type='checkbox'][id*='{clean_text}' i]").first
            if await cb.count() > 0:
                return cb
        except Exception:
            pass

        # 8. Try get_by_text (case-insensitive substring)
        try:
            pattern = re.compile(re.escape(clean_text), re.IGNORECASE)
            loc = page.get_by_text(pattern)
            if await loc.count() > 0:
                return loc.first
        except Exception:
            pass

        # 9. Try interactive tags (a, button, [role='button'], [role='link']) with text
        try:
            pattern = re.compile(re.escape(clean_text), re.IGNORECASE)
            loc = page.locator("a, button, [role='button'], [role='link']").filter(has_text=pattern)
            if await loc.count() > 0:
                return loc.first
        except Exception:
            pass

        return None

    async def find_input_locator(
        self,
        page: Page,
        target_index: Optional[int] = None,
        target_text: Optional[str] = None
    ) -> Optional[Locator]:
        """Specialized locator for editable form elements (inputs, textareas, comboboxes)."""
        if target_index is not None and target_index > 0:
            locator = page.locator(f"[data-aria-id='{target_index}']")
            if await locator.count() > 0:
                return locator.first

        if not target_text:
            first_input = page.locator("textarea, input[type='text'], input[type='search'], input:not([type]), [contenteditable='true']").first
            if await first_input.count() > 0:
                return first_input
            return None

        clean_text = target_text.strip().lower()
        pattern = re.compile(re.escape(clean_text), re.IGNORECASE)

        # 1. Accessible roles for inputs
        for input_role in ["combobox", "searchbox", "textbox"]:
            try:
                loc = page.get_by_role(input_role, name=pattern)
                if await loc.count() > 0 and await loc.first.is_visible(timeout=500):
                    return loc.first
            except Exception:
                pass

        # 2. Label & placeholder
        try:
            loc = page.get_by_label(pattern)
            if await loc.count() > 0 and await loc.first.is_visible(timeout=500):
                return loc.first
        except Exception:
            pass

        try:
            loc = page.get_by_placeholder(pattern)
            if await loc.count() > 0 and await loc.first.is_visible(timeout=500):
                return loc.first
        except Exception:
            pass

        # 3. Direct HTML attribute matches (name, id, aria-label)
        attr_selectors = [
            f"input[name*='{clean_text}' i]",
            f"textarea[name*='{clean_text}' i]",
            f"input[id*='{clean_text}' i]",
            f"textarea[id*='{clean_text}' i]",
            f"input[aria-label*='{clean_text}' i]",
            f"textarea[aria-label*='{clean_text}' i]",
        ]
        for sel in attr_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible(timeout=400):
                    return loc
            except Exception:
                pass

        # 4. Semantic field-type inference
        if any(w in clean_text for w in ["pass", "pwd"]):
            try:
                loc = page.locator("input[type='password']").first
                if await loc.count() > 0 and await loc.is_visible(timeout=500):
                    return loc
            except Exception:
                pass

        if any(w in clean_text for w in ["email", "mail"]):
            try:
                loc = page.locator("input[type='email'], input[name*='email' i]").first
                if await loc.count() > 0 and await loc.is_visible(timeout=500):
                    return loc
            except Exception:
                pass

        if any(w in clean_text for w in ["user", "login", "username"]):
            try:
                loc = page.locator("input[name*='user' i], input[autocomplete*='username' i], input[id*='user' i]").first
                if await loc.count() > 0 and await loc.is_visible(timeout=500):
                    return loc
            except Exception:
                pass

        if "search" in clean_text:
            for sel in [
                "textarea[name='q']",
                "input[name='q']",
                "input[type='search']",
                "[aria-label*='Search' i]:not([role='button'])",
                "textarea",
                "input[type='text']"
            ]:
                try:
                    loc = page.locator(sel).first
                    if await loc.count() > 0 and await loc.is_visible(timeout=300):
                        return loc
                except Exception:
                    pass

        # 5. Associated <label> tag lookup
        try:
            label_loc = page.locator(f"label:has-text('{clean_text}')").first
            if await label_loc.count() > 0:
                for_attr = await label_loc.get_attribute("for")
                if for_attr:
                    inp = page.locator(f"#{for_attr}").first
                    if await inp.count() > 0 and await inp.is_visible(timeout=500):
                        return inp
                nested = label_loc.locator("input, textarea").first
                if await nested.count() > 0 and await nested.is_visible(timeout=500):
                    return nested
        except Exception:
            pass

        # 6. Fallback filter editable elements
        try:
            loc = page.locator("textarea, input, [contenteditable='true']").filter(has_text=pattern).first
            if await loc.count() > 0:
                return loc
        except Exception:
            pass

        return None

    async def capture_screenshot_base64(self, page: Page) -> str:
        """Capture screenshot and encode as base64 string."""
        screenshot_bytes = await page.screenshot(type="jpeg", quality=80)
        return base64.b64encode(screenshot_bytes).decode("utf-8")

    def format_snapshot_for_prompt(self, snapshot: PageSnapshot) -> str:
        """Render a readable, token-efficient text format for the LLM."""
        lines = [
            f"Page Title: {snapshot.title or 'Untitled'}",
            f"Page URL: {snapshot.url}",
            "\nInteractive Elements:"
        ]

        if not snapshot.interactive_elements:
            lines.append("  (No interactive elements found)")
        else:
            for el in snapshot.interactive_elements[:80]:
                parts = [f"[{el.index}] <{el.role}>"]
                if el.text:
                    parts.append(f"text='{el.text}'")
                if el.aria_label and el.aria_label != el.text:
                    parts.append(f"label='{el.aria_label}'")
                if el.placeholder:
                    parts.append(f"placeholder='{el.placeholder}'")
                lines.append("  " + " ".join(parts))

        if snapshot.text_content:
            preview = snapshot.text_content[:800].strip()
            lines.append(f"\nVisible Page Text Preview:\n\"{preview}...\"")

        return "\n".join(lines)


_analyzer_instance: Optional[PageAnalyzer] = None


def get_page_analyzer() -> PageAnalyzer:
    global _analyzer_instance
    if _analyzer_instance is None:
        _analyzer_instance = PageAnalyzer()
    return _analyzer_instance
