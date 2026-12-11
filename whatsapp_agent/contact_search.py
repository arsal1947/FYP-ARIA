"""
Contact and group lookup for the "send a message to X" outbound flow.
Uses neonize's real APIs: client.contact.get_all_contacts() for individual
contacts, and client.get_joined_groups() for groups -- these are two
separate data sources in WhatsApp's model, so a search needs to check both
(e.g. "FYP" is a group name, not a saved contact, and would never show up
searching contacts alone).
"""

import logging
import time
from dataclasses import dataclass
from typing import List

logger = logging.getLogger("aria.whatsapp.contacts")


@dataclass
class ContactMatch:
    jid: object          # JID protobuf object, usable directly in send_message
    display_name: str    # best available name to show/speak to the user
    is_group: bool = False


def _best_name(contact) -> str:
    info = contact.Info
    return info.FullName or info.FirstName or info.PushName or contact.JID.User


def _search_individual_contacts(client, query_lower: str) -> List[ContactMatch]:
    try:
        all_contacts = client.contact.get_all_contacts()
    except Exception as e:
        logger.error(f"Failed to fetch contacts: {e}")
        return []

    matches = []
    for contact in all_contacts:
        info = contact.Info
        candidates = [info.FullName, info.FirstName, info.PushName]
        if any(query_lower in c.lower() for c in candidates if c):
            matches.append(ContactMatch(jid=contact.JID, display_name=_best_name(contact)))
    return matches


def _search_groups(client, query_lower: str, retries: int = 2, retry_delay: float = 1.5) -> List[ContactMatch]:
    """
    Unlike get_all_contacts() (which reads from local synced data),
    get_joined_groups() needs a live round-trip to WhatsApp's servers --
    it can transiently fail with "websocket not connected" if the socket
    briefly drops or is mid-reconnect. A couple of short retries covers
    that without leaving the user stuck on a false "not found."
    """
    last_error = None
    for attempt in range(retries + 1):
        try:
            all_groups = client.get_joined_groups()
            matches = []
            for group in all_groups:
                name = group.GroupName.Name
                if name and query_lower in name.lower():
                    matches.append(ContactMatch(jid=group.JID, display_name=name, is_group=True))
            return matches
        except Exception as e:
            last_error = e
            if attempt < retries:
                logger.warning(f"get_joined_groups failed (attempt {attempt + 1}/{retries + 1}): {e}. Retrying...")
                time.sleep(retry_delay)

    logger.error(f"Failed to fetch groups after {retries + 1} attempts: {last_error}")
    return []


def search_contacts_by_name(client, query: str) -> List[ContactMatch]:
    """
    Case-insensitive substring match against both individual contacts
    (FullName / FirstName / PushName) and joined group names.
    Returns all matches across both -- caller decides how to handle
    0 / 1 / many results.

    Note: if the WhatsApp connection is down when this runs, group search
    will fail (get_joined_groups needs a live socket) while contact search
    may still partially work (it reads local synced data). Callers can
    check client.client.is_connected themselves if they want to give a
    clearer "connection problem" message instead of a plain "not found."
    """
    query_lower = query.strip().lower()
    if not query_lower:
        return []

    contact_matches = _search_individual_contacts(client, query_lower)
    group_matches = _search_groups(client, query_lower)
    return contact_matches + group_matches