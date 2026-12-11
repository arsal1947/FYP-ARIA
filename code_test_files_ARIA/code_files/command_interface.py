# Understanding commands intent and entities
# **What it does:** It takes a natural-language command (e.g. "find my CV"), sends it to the Ollama model (`qwen2.5:7b`) with a system prompt that tells it to act as "ARIA's command interpreter," and parses the model's reply as JSON containing an `intent` (like `search_file`, `organize_files`, `send_email`, `send_whatsapp`, or `unknown`) plus any extracted `entities` (filename, folder, contact, subject, etc.) — returning an error dict if the model's output isn't valid JSON.
# **Does it use a model?** Yes — `parse_command()` calls `ollama.chat(model='qwen2.5:7b', ...)` for every command, so the model does the intent/entity extraction.

# **Note:** It does **not** actually perform any action (no searching, organizing, emailing, or messaging) — it only classifies the command and prints the result for the four test strings.
import ollama
import json

SYSTEM_PROMPT = """You are ARIA's command interpreter.
Given a user's natural language command, extract:
- intent: one of [search_file, organize_files, send_email, send_whatsapp, unknown]
- entities: relevant details (filename, folder, contact, subject, etc.)

Respond ONLY with valid JSON. No explanation, no markdown, just JSON.

Example:
User: "find my resume"
Output: {"intent": "search_file", "entities": {"query": "resume"}}
"""

def parse_command(user_input: str):
    response = ollama.chat(
        model='qwen2.5:7b',
        messages=[
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'user', 'content': user_input}
        ]
    )
    raw = response['message']['content'].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"error": "Model returned invalid JSON", "raw": raw}

if __name__ == "__main__":
    tests = [
        "find my CV from last year",
        "organize my downloads folder",
        "send an email to Alice about tomorrow's meeting",
        "message Rob on whatsapp saying I'll be late"
    ]
    for t in tests:
        print(f"Command: {t}")
        print(parse_command(t))
        print("-" * 40)