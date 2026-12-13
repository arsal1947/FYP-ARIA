import os
import re
import json
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import webbrowser

from dataclasses import dataclass, field
from pathlib import Path
from groq import Groq
from dotenv import load_dotenv


# ============================================================
# CONFIGURATION
# ============================================================

# Locate and load .env from the same folder as this Python file
BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"

load_dotenv(dotenv_path=ENV_FILE)

API_KEY = os.getenv("GROQ_API_KEY")

if not API_KEY:
    raise ValueError(
        f"GROQ_API_KEY not found. Checked: {ENV_FILE}"
    )

MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
DB_FILE = str(BASE_DIR / "aria_contacts.db")

client = Groq(api_key=API_KEY, timeout=60.0, max_retries=3)

# Closing line used above the sender's name in every email.
SIGNATURE_CLOSING = "Best regards,"

# False: if the user gave a purpose but no subject, ARIA derives a subject
#        from that purpose and shows it in the preview for review/editing.
# True:  ARIA always asks for the subject when the user did not give one
#        (a derived suggestion is offered; press Enter to accept it).
ALWAYS_ASK_SUBJECT = False

# Settings keys
KEY_SENDER_NAME = "sender_name"
KEY_DEFAULT_GMAIL_ID = "default_gmail_account_id"
KEY_GMAIL_SETUP_DONE = "gmail_setup_completed"
KEY_CONTACT_SETUP_DONE = "contact_setup_completed"


def require_api_client():
    """Make sure the Groq API client is available."""
    if client is None:
        raise ValueError("Groq API client is not initialized.")


def ask_yes_no(prompt):
    return input(prompt).strip().lower() in ("y", "yes")


# ============================================================
# DATABASE
# ============================================================

def get_connection():
    return sqlite3.connect(DB_FILE)


def initialize_database():
    """
    Create the database tables (safe to run on every start).

    Migrations:
    - Old ARIA databases with a contacts.relationship column are converted
      to the simpler Name + Email structure (existing behaviour).
    - NEW: gmail_accounts table is created if missing. The settings table
      already exists and simply gets new keys (sender_name, default account),
      so existing databases upgrade without data loss.
    """

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            email TEXT NOT NULL
        )
    """)

    # Saved Gmail addresses. Only the address and an optional Chrome profile
    # folder name are stored. Never passwords or cookies.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gmail_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL COLLATE NOCASE UNIQUE,
            browser_profile TEXT
        )
    """)

    cursor.execute("PRAGMA table_info(contacts)")
    columns = [row[1] for row in cursor.fetchall()]

    # Migrate the previous schema: id, name, relationship, email
    if "relationship" in columns:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS contacts_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                email TEXT NOT NULL
            )
        """)

        cursor.execute("""
            INSERT OR IGNORE INTO contacts_new (id, name, email)
            SELECT id, name, email
            FROM contacts
            WHERE name IS NOT NULL AND email IS NOT NULL
        """)

        cursor.execute("DROP TABLE contacts")
        cursor.execute("ALTER TABLE contacts_new RENAME TO contacts")

    conn.commit()
    conn.close()


# ---------------- settings ----------------

def get_setting(key):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT setting_value FROM settings WHERE setting_key = ?",
        (key,)
    )
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def set_setting(key, value):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO settings (setting_key, setting_value)
        VALUES (?, ?)
        ON CONFLICT(setting_key)
        DO UPDATE SET setting_value = excluded.setting_value
    """, (key, value))
    conn.commit()
    conn.close()


def delete_setting(key):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM settings WHERE setting_key = ?", (key,))
    conn.commit()
    conn.close()


# ---------------- contacts ----------------

def get_all_contacts():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, name, email
        FROM contacts
        ORDER BY name COLLATE NOCASE
    """)
    contacts = cursor.fetchall()
    conn.close()
    return contacts


def find_contact(name):
    """Find a saved contact by their exact name, ignoring letter case."""
    if not name:
        return None

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, name, email
        FROM contacts
        WHERE name = ? COLLATE NOCASE
        LIMIT 1
    """, (name.strip(),))
    contact = cursor.fetchone()
    conn.close()
    return contact


def is_valid_email(email):
    """Basic format check; it does not verify that the mailbox exists."""
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", (email or "").strip()))


def add_contact(name, email):
    name = name.strip()
    email = email.strip()

    if not name:
        print("Name cannot be empty.")
        return False

    if not is_valid_email(email):
        print("Please enter a valid email address.")
        return False

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "INSERT INTO contacts (name, email) VALUES (?, ?)",
            (name, email)
        )
        conn.commit()
        print(f"\n✓ Contact '{name}' added successfully.")
        return True

    except sqlite3.IntegrityError:
        print(f"\nA contact named '{name}' already exists.")
        return False

    finally:
        conn.close()


def delete_contact(contact_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


# ---------------- sender name ----------------

def get_sender_name():
    name = get_setting(KEY_SENDER_NAME)
    return name.strip() if name and name.strip() else None


def set_sender_name(name):
    name = re.sub(r"\s+", " ", (name or "").strip())

    if not name:
        print("Name cannot be empty.")
        return False

    if len(name) > 100:
        print("Name is too long (max 100 characters).")
        return False

    set_setting(KEY_SENDER_NAME, name)
    return True


# ---------------- Gmail accounts ----------------

def get_gmail_accounts():
    """Return [(id, email, browser_profile), ...] oldest first."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, email, browser_profile
        FROM gmail_accounts
        ORDER BY id
    """)
    rows = cursor.fetchall()
    conn.close()
    return rows


def get_gmail_account_by_id(account_id):
    for row in get_gmail_accounts():
        if row[0] == account_id:
            return row
    return None


def get_default_gmail_account():
    """
    Return (id, email, browser_profile) of the default account, or None.

    Self-heals: if the stored default no longer exists but other accounts do,
    the oldest saved account becomes the default.
    """
    accounts = get_gmail_accounts()

    if not accounts:
        delete_setting(KEY_DEFAULT_GMAIL_ID)
        return None

    stored = get_setting(KEY_DEFAULT_GMAIL_ID)

    if stored and stored.isdigit():
        for account in accounts:
            if account[0] == int(stored):
                return account

    set_setting(KEY_DEFAULT_GMAIL_ID, str(accounts[0][0]))
    return accounts[0]


def add_gmail_account(email):
    """Save a Gmail address. The first saved account becomes the default."""
    email = (email or "").strip()

    if not is_valid_email(email):
        print("Please enter a valid email address.")
        return False

    domain = email.rsplit("@", 1)[1].lower()
    if domain not in ("gmail.com", "googlemail.com"):
        print(
            f"  Note: {domain} is not a gmail.com address. "
            "It only works if it is a Google / Google Workspace account."
        )

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "INSERT INTO gmail_accounts (email) VALUES (?)", (email,)
        )
        new_id = cursor.lastrowid
        conn.commit()
    except sqlite3.IntegrityError:
        print(f"\n'{email}' is already saved.")
        return False
    finally:
        conn.close()

    if get_default_gmail_account() is None or len(get_gmail_accounts()) == 1:
        set_setting(KEY_DEFAULT_GMAIL_ID, str(new_id))
        print(f"\n✓ '{email}' saved and set as your default account.")
    else:
        print(f"\n✓ '{email}' saved.")

    return True


def delete_gmail_account(account_id):
    """Delete an account. If it was the default, pick another automatically."""
    current_default = get_default_gmail_account()
    was_default = bool(current_default and current_default[0] == account_id)

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM gmail_accounts WHERE id = ?", (account_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()

    if deleted and was_default:
        delete_setting(KEY_DEFAULT_GMAIL_ID)
        get_default_gmail_account()  # self-heal picks another if available

    return deleted


def set_default_gmail_account(account_id):
    if get_gmail_account_by_id(account_id) is None:
        return False
    set_setting(KEY_DEFAULT_GMAIL_ID, str(account_id))
    return True


def set_account_browser_profile(account_id, profile):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE gmail_accounts SET browser_profile = ? WHERE id = ?",
        (profile or None, account_id)
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


# ============================================================
# FIRST-RUN SETUP
# ============================================================

def setup_sender_name():
    print("\nWhat name should appear in your email signature?")
    while True:
        name = input("  Your full name or preferred sender name: ")
        if set_sender_name(name):
            print(f"\n✓ Signature name saved: {get_sender_name()}")
            return


def setup_gmail_accounts():
    print("\nAdd the Gmail address(es) you send email from.")
    print("(Only the address is saved. ARIA never asks for passwords.)")

    if not ask_yes_no("  Add a Gmail address now? (y/n): "):
        print(
            "\nYou can add one later in Settings → Gmail accounts. "
            "You'll need at least one before composing."
        )
        return

    while True:
        email = input("\n  Gmail address: ").strip()

        if add_gmail_account(email):
            if not ask_yes_no("\n  Add another Gmail address? (y/n): "):
                break
        else:
            if not ask_yes_no("  Try again? (y/n): "):
                break


def setup_contacts():
    """
    Ask about frequent contacts only once.

    The decision is saved even if the user chooses 'no' or skips
    adding contacts. Contacts can still be added from the menu later.
    """
    print("\nWould you like to add people you frequently contact?")

    choice = input("  Add contacts now? (y/n): ").strip().lower()

    if choice in ("y", "yes"):
        while True:
            print("\n" + "-" * 50)
            name = input("  Name: ").strip()
            email = input("  Email: ").strip()

            if add_contact(name, email):
                again = input(
                    "\n  Add another contact? (y/n): "
                ).strip().lower()

                if again not in ("y", "yes"):
                    break
            else:
                retry = input(
                    "  Try adding this contact again? (y/n): "
                ).strip().lower()
                if retry not in ("y", "yes"):
                    break
    else:
        print("\nYou can add contacts later from the Contacts menu.")


def first_run_setup():
    """
    Each step runs only if it hasn't been completed before, so existing users
    upgrading from the old version are asked only for what's new.
    """
    need_name = get_sender_name() is None
    need_gmail = get_setting(KEY_GMAIL_SETUP_DONE) != "true"
    need_contacts = get_setting(KEY_CONTACT_SETUP_DONE) != "true"

    if not (need_name or need_gmail or need_contacts):
        return

    print("\n" + "=" * 60)
    print("  Welcome to ARIA")
    print("=" * 60)

    if need_name:
        setup_sender_name()

    if need_gmail:
        setup_gmail_accounts()
        set_setting(KEY_GMAIL_SETUP_DONE, "true")

    if need_contacts:
        setup_contacts()
        set_setting(KEY_CONTACT_SETUP_DONE, "true")


# ============================================================
# SETTINGS MENU
# ============================================================

def manage_sender_name():
    current = get_sender_name()
    print(f"\n  Current sender name: {current or '(not set)'}")

    new_name = input("  New name (leave blank to keep current): ")

    if not new_name.strip():
        print("  No change made.")
        return

    if set_sender_name(new_name):
        print(f"\n✓ Sender name updated to: {get_sender_name()}")


def print_gmail_accounts():
    accounts = get_gmail_accounts()
    default = get_default_gmail_account()

    if not accounts:
        print("\n  No Gmail accounts saved yet.")
        return accounts

    print(f"\n  Default account: {default[1] if default else '(none)'}")
    print("\n  Saved Gmail accounts:")
    for account_id, email, profile in accounts:
        tags = []
        if default and account_id == default[0]:
            tags.append("default")
        if profile:
            tags.append(f"Chrome profile: {profile}")
        suffix = f"  ({', '.join(tags)})" if tags else ""
        print(f"    [{account_id}] {email}{suffix}")

    print(
        "\n  Note: saved addresses are not verified. Gmail will ask you to "
        "sign in\n  in your browser if that account isn't logged in."
    )
    return accounts


def pick_account_id(prompt):
    raw = input(prompt).strip()
    if not raw.isdigit():
        print("  Please enter a valid account ID.")
        return None
    if get_gmail_account_by_id(int(raw)) is None:
        print("  Account not found.")
        return None
    return int(raw)


def manage_gmail_accounts():
    while True:
        print("\n" + "=" * 50)
        print("  ARIA — Gmail Accounts")
        print("=" * 50)
        default = get_default_gmail_account()
        print(f"  Default account: {default[1] if default else '(none)'}")
        print("\n  [1] View accounts")
        print("  [2] Add account")
        print("  [3] Delete account")
        print("  [4] Change default account")
        print("  [5] Set Chrome profile for an account (optional)")
        print("  [6] Back")

        choice = input("\n  Your choice (1-6): ").strip()

        if choice == "1":
            print_gmail_accounts()

        elif choice == "2":
            add_gmail_account(input("\n  Gmail address: "))
            set_setting(KEY_GMAIL_SETUP_DONE, "true")

        elif choice == "3":
            if not print_gmail_accounts():
                continue
            account_id = pick_account_id("\n  Account ID to delete: ")
            if account_id is None:
                continue
            account = get_gmail_account_by_id(account_id)
            if not ask_yes_no(f"  Delete {account[1]}? (y/n): "):
                print("  Cancelled.")
                continue
            if delete_gmail_account(account_id):
                print("\n✓ Account deleted.")
                new_default = get_default_gmail_account()
                if new_default:
                    print(f"  Default account is now: {new_default[1]}")
                else:
                    print("  No accounts left. Add one before composing.")

        elif choice == "4":
            accounts = print_gmail_accounts()
            if len(accounts) < 2:
                if accounts:
                    print("  Only one account saved. Add another to switch.")
                continue
            account_id = pick_account_id("\n  New default account ID: ")
            if account_id is not None and set_default_gmail_account(account_id):
                print(
                    "\n✓ Default account is now: "
                    f"{get_gmail_account_by_id(account_id)[1]}"
                )

        elif choice == "5":
            if not print_gmail_accounts():
                continue
            detected = detect_chrome_profiles()
            if detected:
                print("\n  Chrome profiles found on this computer:")
                for folder, name, user_email in detected:
                    print(f"    {folder}  —  {name}  {user_email or '(not signed in to Chrome)'}")
            print(
                "\n  If you use a separate Chrome profile for this account, enter\n"
                "  its folder name (e.g. Default, Profile 1) so ARIA opens Gmail\n"
                "  in that profile. Leave blank to clear."
            )
            account_id = pick_account_id("\n  Account ID: ")
            if account_id is None:
                continue
            profile = input("  Chrome profile folder name: ").strip()
            set_account_browser_profile(account_id, profile)
            print("\n✓ Saved." if profile else "\n✓ Profile cleared.")

        elif choice == "6":
            return

        else:
            print("Please enter 1-6.")


def settings_menu():
    while True:
        print("\n" + "=" * 50)
        print("  ARIA — Settings")
        print("=" * 50)
        default = get_default_gmail_account()
        print(f"  Sender name     : {get_sender_name() or '(not set)'}")
        print(f"  Default Gmail   : {default[1] if default else '(none)'}")
        print("\n  [1] Edit sender name")
        print("  [2] Gmail accounts")
        print("  [3] Manage contacts")
        print("  [4] Back to main menu")

        choice = input("\n  Your choice (1-4): ").strip()

        if choice == "1":
            manage_sender_name()
        elif choice == "2":
            manage_gmail_accounts()
        elif choice == "3":
            manage_contacts()
        elif choice == "4":
            return
        else:
            print("Please enter 1, 2, 3 or 4.")


# ============================================================
# CONTACT MANAGEMENT
# ============================================================

def manage_contacts():
    while True:
        print("\n" + "=" * 50)
        print("  ARIA — Contacts")
        print("=" * 50)
        print("  [1] View contacts")
        print("  [2] Add contact")
        print("  [3] Delete contact")
        print("  [4] Back to settings")

        choice = input("\n  Your choice (1-4): ").strip()

        if choice == "1":
            contacts = get_all_contacts()

            if not contacts:
                print("\nNo contacts saved yet.")
            else:
                print("\nSaved contacts:")
                for contact_id, name, email in contacts:
                    print(f"  [{contact_id}] {name} — {email}")

        elif choice == "2":
            name = input("\n  Name: ").strip()
            email = input("  Email: ").strip()
            add_contact(name, email)

        elif choice == "3":
            contacts = get_all_contacts()

            if not contacts:
                print("\nThere are no contacts to delete.")
                continue

            print("\nSaved contacts:")
            for contact_id, name, email in contacts:
                print(f"  [{contact_id}] {name} — {email}")

            raw_id = input("\n  Enter contact ID to delete: ").strip()

            if not raw_id.isdigit():
                print("Please enter a valid contact ID.")
                continue

            if delete_contact(int(raw_id)):
                print("\n✓ Contact deleted.")
            else:
                print("\nContact not found.")

        elif choice == "4":
            return

        else:
            print("Please enter 1, 2, 3 or 4.")


def ask_to_add_contact(recipient_name):
    """
    Returns an email address for an unknown recipient, or None if the user
    cancels. Declining to SAVE no longer ends the workflow: ARIA still asks
    for the address so the email can continue.
    """
    print(f"\nARIA: I don't have '{recipient_name}' in your contacts.")

    if ask_yes_no("Would you like to save this person as a contact? (y/n): "):
        while True:
            email = input(
                f"  Email address for {recipient_name} (blank to cancel): "
            ).strip()

            if not email:
                return None

            if not is_valid_email(email):
                print("Please enter a valid email address.")
                continue

            if add_contact(recipient_name, email):
                contact = find_contact(recipient_name)
                return contact[2] if contact else email

            # If the name already exists, offer the saved email.
            existing = find_contact(recipient_name)
            if existing and ask_yes_no(
                f"Use the saved email ({existing[2]})? (y/n): "
            ):
                return existing[2]

            return None

    # Not saving: still need an address for this one email.
    while True:
        email = input(
            f"  Email address for {recipient_name} "
            "(this email only, blank to cancel): "
        ).strip()

        if not email:
            return None

        if is_valid_email(email):
            return email

        print("Please enter a valid email address.")


# ============================================================
# AI RESPONSE HELPERS
# ============================================================

def extract_json(raw):
    """Parse JSON returned by the model, including fenced JSON responses."""
    raw = (raw or "").strip()

    if raw.startswith("```"):
        raw = raw.split("```", 1)[1]
        if raw.endswith("```"):
            raw = raw[:-3]
        raw = raw.strip()
        if raw.lower().startswith("json"):
            raw = raw[4:].strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Fall back to the outermost {...} if the model added extra text.
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start:end + 1])
        raise


def appears_in(value, text):
    """True if value occurs in text (case-insensitive). Guards against
    the model 'extracting' things the user never wrote."""
    return bool(value) and value.strip().lower() in (text or "").lower()


_CLOSING_RE = re.compile(
    r"^(best regards|kind regards|warm regards|regards|sincerely|"
    r"yours sincerely|yours truly|best wishes|best|cheers|thanks|thank you)"
    r"[,.!]*$",
    re.IGNORECASE
)


def strip_closing(body):
    """
    Remove a sign-off (and name) the model may have added at the end, because
    ARIA appends the closing + saved sender name itself.
    """
    body = (body or "").strip()
    lines = body.split("\n")

    for i in range(len(lines) - 1, max(len(lines) - 5, -1), -1):
        if not _CLOSING_RE.match(lines[i].strip()):
            continue

        trailing = [l.strip() for l in lines[i + 1:] if l.strip()]
        looks_like_name_lines = (
            len(trailing) <= 2
            and all(len(l) <= 40 and l[-1] not in ".!?" for l in trailing)
        )

        if looks_like_name_lines:
            stripped = "\n".join(lines[:i]).rstrip()
            return stripped or body

    return body


def build_full_body(body, sender_name):
    return f"{body.rstrip()}\n\n{SIGNATURE_CLOSING}\n{sender_name}"


# ============================================================
# CONVERSATION STATE
# ============================================================

@dataclass
class EmailDraft:
    """Everything ARIA knows so far. next_missing() says what it's waiting for."""
    request: str
    recipient_name: str = ""
    recipient_email: str = ""
    subject: str = ""
    subject_source: str = ""      # "user" | "generated" | "edited"
    message: str = ""             # what the user wants to communicate
    purpose: str = ""
    tone: str = ""
    body: str = ""                # body WITHOUT the signature
    clarifications: list = field(default_factory=list)

    def facts(self):
        """The only text the model may take facts from."""
        return "\n".join([self.request] + self.clarifications)

    def next_missing(self):
        if not self.recipient_email:
            return "recipient"
        if not self.message:
            return "message"
        return None


# ============================================================
# STEP 1 — INTENT EXTRACTION
# ============================================================

INTENT_PROMPT = """
You are ARIA's command interpreter.

Extract these fields from the user's command:
- intent: "send_email" or "other"
- recipient_name: the requested person's name, or an empty string
- recipient_email: an email address ONLY if the user explicitly wrote it,
  otherwise null
- subject: ONLY if the user explicitly gave a subject (e.g. "with subject X",
  "subject: X", "titled X"), copied exactly as written. Otherwise null.
  NEVER create a subject yourself.
- message: what the user wants to communicate, kept short and using ONLY
  facts the user provided. null if the user named only a recipient (and/or
  a subject) and did not say what the email should say.
- purpose: a short label such as invitation, apology, request, academic,
  follow-up, update, or general (null if message is null)
- tone: one of formal, professional, friendly, casual, academic,
  or null if there is nothing to base it on

Rules:
1. Never invent or assume information.
2. Do not create dates, times, locations, people, event details,
   reasons, schedules, or other facts.
3. Do not expand the request.
4. Return only valid JSON, with no Markdown.

Examples:

Input: "email to Arsal"
Output: {"intent":"send_email","recipient_name":"Arsal","recipient_email":null,
"subject":null,"message":null,"purpose":null,"tone":null}

Input: "write mail to arsal to attend get-together tonight"
Output: {"intent":"send_email","recipient_name":"arsal","recipient_email":null,
"subject":null,"message":"Attend the get-together tonight","purpose":"invitation",
"tone":"friendly"}

Input: "Write an email to Arsal with subject Project Update."
Output: {"intent":"send_email","recipient_name":"Arsal","recipient_email":null,
"subject":"Project Update","message":null,"purpose":null,"tone":null}

Input: "Write an email to Arsal with subject Meeting Update and tell him the meeting has been postponed"
Output: {"intent":"send_email","recipient_name":"Arsal","recipient_email":null,
"subject":"Meeting Update","message":"The meeting has been postponed",
"purpose":"update","tone":"professional"}
"""


def parse_command(user_input):
    require_api_client()

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": INTENT_PROMPT},
            {"role": "user", "content": user_input}
        ],
        temperature=0.1
    )

    raw = response.choices[0].message.content or ""

    try:
        return extract_json(raw)
    except json.JSONDecodeError:
        return {"error": "Could not parse intent", "raw": raw}


def draft_from_intent(user_input, intent_data):
    """Build an EmailDraft, discarding anything the user didn't literally write."""
    draft = EmailDraft(request=user_input)

    draft.recipient_name = str(intent_data.get("recipient_name") or "").strip()

    email = str(intent_data.get("recipient_email") or "").strip()
    if email and appears_in(email, user_input):
        draft.recipient_email = email

    # An email address typed in the name slot is still an address.
    if "@" in draft.recipient_name and not draft.recipient_email:
        if appears_in(draft.recipient_name, user_input):
            draft.recipient_email = draft.recipient_name
        draft.recipient_name = ""

    subject = str(intent_data.get("subject") or "").strip()
    if subject and appears_in(subject, user_input):
        draft.subject = re.sub(r"\s+", " ", subject)
        draft.subject_source = "user"

    draft.message = str(intent_data.get("message") or "").strip()
    draft.purpose = str(intent_data.get("purpose") or "").strip()
    draft.tone = str(intent_data.get("tone") or "").strip()

    return draft


# ============================================================
# STEP 2 — EMAIL GENERATION
# ============================================================

def generate_email(draft, sender_name):
    """
    Returns {"subject", "body", "purpose", "tone"}.
    The body never contains the signature; ARIA appends it afterwards.
    """
    require_api_client()

    if draft.subject_source == "user":
        subject_rule = (
            f'The user supplied this subject: "{draft.subject}". '
            "Return it unchanged in the subject field."
        )
    else:
        subject_rule = (
            "The user gave no subject. Write a short subject (max 10 words) "
            "that only summarises the user's message. It must not add any "
            "information the user did not provide."
        )

    prompt = f"""
You are ARIA's email writing assistant.

Write a clear, natural email based on the user's request.

USER'S REQUEST AND CLARIFICATIONS (the ONLY source of facts):
{draft.facts()}

WHAT THE USER WANTS TO COMMUNICATE:
{draft.message}

Recipient: {draft.recipient_name}
Tone hint: {draft.tone or "choose what fits the message"}
Sender: {sender_name}

SUBJECT:
{subject_rule}

FACTUALITY RULES — FOLLOW STRICTLY:
1. The user's request above is the only source of factual information.
2. Do not invent or assume dates, times, locations, addresses, event details,
   people, activities, prices, refreshments, parking, attachments, project
   details, personal background, reasons, or explanations.
3. Do not add fictional placeholders such as [location], [time], or [date].
4. If information is missing, leave it out. Do not ask the recipient to confirm
   details that the user never mentioned unless that is part of the request.
5. You may improve grammar, spelling, politeness, sentence structure, and flow.
6. Preserve the factual meaning of the user's request exactly.
7. Do not expand a short request into a fictional scenario.
8. Do not claim something happened unless the user explicitly said it happened.
9. If the request contains only one or two facts, keep the email short.

STYLE:
- Start with a greeting: "Dear ..." for formal/academic, "Hi ..." otherwise.
- Write naturally and concisely, no corporate jargon or filler.
- Around 40–80 words is a guide, NOT a minimum. Shorter is fine.
- Do NOT write a closing line (like "Best regards") or the sender's name.
  The closing and signature are added automatically.

Return ONLY valid JSON in this format:
{{
  "subject": "subject line",
  "body": "greeting and email text, without closing or signature",
  "purpose": "one-word purpose label",
  "tone": "formal | professional | friendly | casual | academic"
}}
"""

    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3
    )

    raw = response.choices[0].message.content or ""

    try:
        data = extract_json(raw)
        if not isinstance(data, dict):
            raise ValueError("The model response was not a JSON object.")
    except (json.JSONDecodeError, ValueError):
        print("\nARIA could not format the generated email correctly.")
        # No subject is invented here; ARIA will ask for one.
        return {
            "subject": "",
            "body": strip_closing(raw),
            "purpose": draft.purpose,
            "tone": draft.tone
        }

    subject = re.sub(r"\s+", " ", str(data.get("subject") or "")).strip()

    return {
        "subject": subject,
        "body": strip_closing(str(data.get("body") or "")),
        "purpose": str(data.get("purpose") or draft.purpose or "general").strip(),
        "tone": str(data.get("tone") or draft.tone or "professional").strip()
    }


def apply_generated(draft, result):
    """Copy a generation result into the draft, respecting user-set subjects."""
    draft.body = result["body"]
    draft.purpose = result["purpose"] or draft.purpose
    draft.tone = result["tone"] or draft.tone

    # An explicit (or hand-edited) subject is never overwritten.
    if draft.subject_source in ("user", "edited"):
        return

    if result["subject"]:
        draft.subject = result["subject"]
        draft.subject_source = "generated"


# ============================================================
# STEP 3 — OPEN GMAIL IN THE CORRECT ACCOUNT
# ============================================================

def build_gmail_url(account_email, to, subject, body):
    """Plain Gmail compose URL (with an authuser hint). On its own this is NOT
    reliable for picking an account: Gmail may ignore the hint and open
    whichever account is already active in the browser."""
    params = urllib.parse.urlencode(
        {
            "authuser": account_email,
            "view": "cm",
            "fs": "1",
            "to": to,
            "su": subject,
            "body": body
        },
        quote_via=urllib.parse.quote
    )
    return f"https://mail.google.com/mail/?{params}"


def build_account_chooser_url(account_email, compose_url):
    """
    Send the browser through Google's account chooser with the intended
    address as a login hint, then continue to the compose window. Google
    either continues with that account (if it's signed in) or shows a
    sign-in / account picker with that address. It doesn't silently reuse
    whichever account happens to be active.
    """
    params = urllib.parse.urlencode(
        {"Email": account_email, "continue": compose_url},
        quote_via=urllib.parse.quote
    )
    return f"https://accounts.google.com/AccountChooser?{params}"


def find_chrome():
    if sys.platform == "darwin":
        return "open" if Path("/Applications/Google Chrome.app").exists() else None

    if sys.platform.startswith("win"):
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                path = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
                if path.exists():
                    return str(path)

    for name in (
        "google-chrome", "google-chrome-stable", "chrome",
        "chromium", "chromium-browser"
    ):
        found = shutil.which(name)
        if found:
            return found

    return None


def chrome_user_data_dir():
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "Google" / "Chrome" / "User Data" if base else None
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    return Path.home() / ".config" / "google-chrome"


def detect_chrome_profiles():
    """
    Return [(folder_name, display_name, google_email), ...] from Chrome's
    'Local State' file. Only profile names and the email each profile is
    signed in with are read. No passwords or cookies. Profiles not signed in
    to Chrome itself have an empty email.
    """
    data_dir = chrome_user_data_dir()
    if not data_dir:
        return []

    try:
        with open(data_dir / "Local State", "r", encoding="utf-8") as f:
            cache = json.load(f).get("profile", {}).get("info_cache", {})
    except (OSError, ValueError):
        return []

    return [
        (folder, info.get("name", folder), info.get("user_name", ""))
        for folder, info in cache.items()
        if isinstance(info, dict)
    ]


def find_profile_for_email(email):
    """Chrome profile folder signed in with this Google email, or None."""
    for folder, _, user_email in detect_chrome_profiles():
        if user_email and user_email.lower() == email.lower():
            return folder
    return None


def launch_in_chrome_profile(url, profile):
    chrome = find_chrome()
    if not chrome:
        return False

    try:
        if sys.platform == "darwin":
            cmd = [
                "open", "-na", "Google Chrome", "--args",
                f"--profile-directory={profile}", url
            ]
        else:
            cmd = [chrome, f"--profile-directory={profile}", url]

        subprocess.Popen(cmd)
        return True
    except OSError:
        return False


def open_gmail(account, to, subject, body):
    """
    account: (id, email, browser_profile).

    - With a saved Chrome profile: opens the compose URL inside that profile.
      Separate profiles = separate Google sessions, the only fully reliable way.
    - Without one: goes through Google's account chooser with the address as a
      hint, so Google asks for / confirms that account.
    Returns True if a browser was launched. Never claims the account is signed in.
    """
    _, account_email, profile = account
    compose_url = build_gmail_url(account_email, to, subject, body)

    if not profile:
        profile = find_profile_for_email(account_email)
        if profile:
            print(f"  Found Chrome profile '{profile}' signed in as {account_email}.")

    if profile:
        if launch_in_chrome_profile(compose_url, profile):
            return True
        print(
            f"  Couldn't launch Chrome profile '{profile}'. "
            "Using your default browser instead."
        )

    return bool(webbrowser.open(build_account_chooser_url(account_email, compose_url)))


# ============================================================
# STEP 4 — EMAIL PREVIEW
# ============================================================

def show_preview(to, purpose, tone, subject, body, account_email=None):
    print("\n" + "─" * 60)
    print("  EMAIL PREVIEW")
    print("─" * 60)
    print(f"  Recipient : {to}")
    if account_email:
        print(f"  Gmail     : {account_email}")
    print(f"  Purpose   : {(purpose or 'General').title()}")
    print(f"  Tone      : {(tone or 'Professional').title()}")
    print(f"  Subject   : {subject}")
    print("\n  Body:\n")

    for line in body.split("\n"):
        print(f"    {line}")

    print("─" * 60)


# ============================================================
# STEP 5 — CONVERSATION HELPERS
# ============================================================

def ensure_sender_name():
    """Safety net: the name is normally set at first run."""
    if get_sender_name():
        return True

    print("\nARIA: I need your sender name for the email signature.")
    name = input("  Your full name: ")
    return set_sender_name(name)


def ensure_gmail_account():
    """Return the default account, asking the user to add one if none exist."""
    account = get_default_gmail_account()
    if account:
        return account

    print("\nARIA: You have no Gmail account saved yet.")
    if not ask_yes_no("  Add one now? (y/n): "):
        return None

    email = input("  Gmail address: ").strip()
    if add_gmail_account(email):
        set_setting(KEY_GMAIL_SETUP_DONE, "true")
        return get_default_gmail_account()

    return None


def resolve_recipient(draft):
    """Fill draft.recipient_name / recipient_email. False = cancelled."""

    # Nothing identified at all: ask once.
    if not draft.recipient_name and not draft.recipient_email:
        answer = input(
            "\n  ARIA: Who would you like to email? (name or email): "
        ).strip()

        if not answer:
            return False

        if "@" in answer:
            draft.recipient_email = answer
        else:
            draft.recipient_name = answer

    # The user gave an email address directly.
    if draft.recipient_email:
        if not is_valid_email(draft.recipient_email):
            print("\n  ARIA: The recipient email address is not valid.")
            return False

        if not draft.recipient_name:
            draft.recipient_name = draft.recipient_email.split("@")[0]
        elif not find_contact(draft.recipient_name):
            # Offer to save, but the workflow continues either way.
            if ask_yes_no(
                f"\n  Save {draft.recipient_name} "
                f"({draft.recipient_email}) as a contact? (y/n): "
            ):
                add_contact(draft.recipient_name, draft.recipient_email)

        return True

    # Name only: look it up.
    contact = find_contact(draft.recipient_name)

    if contact:
        _, draft.recipient_name, draft.recipient_email = contact
        return True

    email = ask_to_add_contact(draft.recipient_name)

    if not email:
        return False

    draft.recipient_email = email
    return True


def collect_message(draft):
    """Ask what to write. Asked at most 3 times; the user can type 'cancel'."""
    for _ in range(3):
        answer = input(
            f"\n  ARIA: What would you like to write to "
            f"{draft.recipient_name}?\n  You: "
        ).strip()

        if answer.lower() in ("cancel", "/cancel"):
            return False

        if answer:
            draft.message = answer
            draft.clarifications.append(answer)
            return True

        print("  ARIA: I need to know what you'd like to say (or type 'cancel').")

    return False


def ask_for_subject(draft, suggestion=""):
    """Ask for the subject. If a suggestion exists, Enter accepts it."""
    for _ in range(3):
        if suggestion:
            answer = input(
                f"\n  ARIA: Subject? (Enter to use: \"{suggestion}\"): "
            ).strip()
            answer = answer or suggestion
        else:
            answer = input("\n  ARIA: What should the subject be? ").strip()

        answer = re.sub(r"\s+", " ", answer)

        if answer:
            draft.subject = answer
            draft.subject_source = "user"
            return True

        print("  ARIA: The subject can't be empty.")

    return False


def read_multiline(prompt_text):
    print(prompt_text)
    print("  (Type /done on its own line to finish, /cancel to abort.)")
    lines = []

    while True:
        line = input("  > ")
        if line.strip() == "/done":
            break
        if line.strip() == "/cancel":
            return None
        lines.append(line)

    return "\n".join(lines).strip()


# ============================================================
# STEP 6 — MAIN EMAIL AGENT
# ============================================================

def run_email_agent():
    print("\n" + "=" * 60)
    print("  ARIA — Email Agent")
    print(f"  Groq + {MODEL}")
    print("=" * 60)

    if not ensure_sender_name():
        print("\n  ARIA: Email cancelled (no sender name).")
        return

    account = ensure_gmail_account()
    if not account:
        print("\n  ARIA: Email cancelled. Add a Gmail account in Settings first.")
        return

    user_input = input("\n  You: ").strip()

    if not user_input:
        print("\n  ARIA: Please enter a command.")
        return

    print("\n  [1/3] Understanding your command...")

    try:
        intent_data = parse_command(user_input)
    except Exception as error:
        print(f"\n  ARIA: Could not process the command: {error}")
        return

    if "error" in intent_data:
        print("\n  ARIA: Sorry, I couldn't understand the command.")
        return

    if intent_data.get("intent") != "send_email":
        print("\n  ARIA: This does not look like an email command.")
        return

    draft = draft_from_intent(user_input, intent_data)

    # ---- collect whatever is still missing, one thing at a time ----
    while True:
        missing = draft.next_missing()

        if missing is None:
            break

        if missing == "recipient":
            if not resolve_recipient(draft):
                print("\n  ARIA: Email cancelled.")
                return

        elif missing == "message":
            if not collect_message(draft):
                print("\n  ARIA: Email cancelled.")
                return

    print(f"\n  Recipient  : {draft.recipient_name} ({draft.recipient_email})")
    if draft.subject_source == "user":
        print(f"  Subject    : {draft.subject}")
    print(f"  Message    : {draft.message}")

    # ---- generate ----
    sender_name = get_sender_name()

    print("\n  [2/3] Writing email...")

    try:
        result = generate_email(draft, sender_name)
    except Exception as error:
        print(f"\nARIA: Email generation failed: {error}")
        return

    if not result["body"]:
        print("\nARIA: The generated email was empty. Please try again.")
        return

    apply_generated(draft, result)

    # A subject is never invented: ask if none could be derived, or if the
    # configuration says to always confirm it.
    if draft.subject_source != "user":
        if not draft.subject or ALWAYS_ASK_SUBJECT:
            if not ask_for_subject(draft, suggestion=draft.subject):
                print("\n  ARIA: Email cancelled (no subject).")
                return

    print("\n  [3/3] Email ready!")

    # ---- review / confirm ----
    while True:
        # Re-read in case nothing changed; account may be switched in Settings
        # only between emails, but stay defensive if it was deleted.
        account = get_default_gmail_account()
        if not account:
            print("\n  ARIA: No Gmail account is saved anymore. Cancelled.")
            return

        full_body = build_full_body(draft.body, sender_name)

        show_preview(
            draft.recipient_email,
            draft.purpose,
            draft.tone,
            draft.subject,
            full_body,
            account[1]
        )

        print("\n  Options:")
        print("  [1] Confirm — Open Gmail")
        print("  [2] Edit recipient email")
        print("  [3] Edit subject")
        print("  [4] Edit body")
        print("  [5] Regenerate email")
        print("  [6] Cancel")

        choice = input("\n  Your choice (1-6): ").strip()

        if choice == "1":
            print(f"\n  Opening Gmail for {account[1]} in your browser...")

            opened = open_gmail(
                account,
                draft.recipient_email,
                draft.subject,
                full_body
            )

            if opened:
                print("\n  ✓ Gmail compose window opened.")
                print("  Recipient, subject and body have been pre-filled.")
                print(
                    f"  If Google asks you to choose or sign in, pick {account[1]}. "
                    "ARIA can't tell whether you're signed in."
                )
                if not account[2] and len(get_gmail_accounts()) > 1:
                    print(
                        "  Tip: for guaranteed account separation, set a Chrome "
                        "profile for this account\n  (Settings → Gmail accounts → 5)."
                    )
                print("  Check the sending account, then click Send yourself.")
                print("\n  Activity Log → Email draft prepared")
                print(
                    f"  Recipient: {draft.recipient_email} | "
                    f"Account: {account[1]} | Status: draft_prepared"
                )
            else:
                print("\n  ✗ Couldn't open a browser on this machine.")
                print("  Your draft was not lost. Choose Confirm again to retry.")
                continue

            break

        elif choice == "2":
            new_email = input("  New recipient email: ").strip()
            if is_valid_email(new_email):
                draft.recipient_email = new_email
            else:
                print("  Invalid email address. Recipient was not changed.")

        elif choice == "3":
            new_subject = re.sub(r"\s+", " ", input("  New subject: ")).strip()
            if new_subject:
                draft.subject = new_subject
                draft.subject_source = "edited"
            else:
                print("  Subject cannot be empty.")

        elif choice == "4":
            print(f"\n  Current body:\n\n{draft.body}\n")
            new_body = read_multiline("  Enter the new body (the signature is added for you):")

            if new_body is None:
                print("  Edit cancelled.")
            elif new_body:
                draft.body = strip_closing(new_body)
            else:
                print("  Body cannot be empty.")

        elif choice == "5":
            print("\n  Regenerating email...")
            try:
                result = generate_email(draft, sender_name)
                if result["body"]:
                    apply_generated(draft, result)
                else:
                    print("  Generated body was empty; keeping previous draft.")
            except Exception as error:
                print(f"  Regeneration failed: {error}")

        elif choice == "6":
            print("\n  Cancelled. No email was sent.")
            break

        else:
            print("  Please enter 1, 2, 3, 4, 5 or 6.")


# ============================================================
# MAIN MENU
# ============================================================

def main():
    initialize_database()
    first_run_setup()

    while True:
        print("\n" + "=" * 50)
        print("  ARIA — Email Assistant")
        print("=" * 50)
        print("  [1] Compose an email")
        print("  [2] Settings")
        print("  [3] Exit")

        choice = input("\n  Your choice (1-3): ").strip()

        if choice == "1":
            run_email_agent()
        elif choice == "2":
            settings_menu()
        elif choice == "3":
            print("\nGoodbye!")
            break
        else:
            print("Please enter 1, 2 or 3.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n\nGoodbye!")
