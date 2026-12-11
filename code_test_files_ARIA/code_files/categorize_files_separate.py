# Categorize files again where they are inside folder or loosly bound and then move them to separate places
# **What it does:** It scans every file inside `test_files` (including nested subfolders), sends each file's extracted text to the Ollama model to classify it into one of five categories (Work, Personal, Study, Finance, Other), then copies each file into its **own separate destination folder on the Desktop** — e.g. `WorkFiles`, `PersonalFiles`, `StudyMaterial`, `FinanceDocs`, `Misc` — skipping files that already exist at the destination.
# **Does it use a model?** Yes — `categorize_by_content()` calls `ollama.chat(model='qwen2.5:7b', ...)` for every file, so the model decides each file's category.
# **Difference from the previous version:** Instead of putting all categories under one parent folder (`Organized\<Category>\`), this version maps each category to a **different top-level Desktop folder** via the `CATEGORY_DESTINATIONS` dictionary.

import ollama
import shutil
from pathlib import Path

CATEGORIES = ["Work", "Personal", "Study", "Finance", "Other"]
SOURCE = Path("test_files")

CATEGORY_DESTINATIONS = {
    "Work": Path(r"C:\Users\HP\Desktop\WorkFiles"),
    "Personal": Path(r"C:\Users\HP\Desktop\PersonalFiles"),
    "Study": Path(r"C:\Users\HP\Desktop\StudyMaterial"),
    "Finance": Path(r"C:\Users\HP\Desktop\FinanceDocs"),
    "Other": Path(r"C:\Users\HP\Desktop\Misc"),
}


def extract_text(file_path: Path, max_chars=2000) -> str:
    ext = file_path.suffix.lower()
    text = ""
    try:
        if ext == '.txt':
            text = file_path.read_text(encoding='utf-8', errors='ignore')

        elif ext == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(str(file_path))
            for page in reader.pages[:3]:
                text += page.extract_text() or ""

        elif ext == '.docx':
            import docx
            doc = docx.Document(str(file_path))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            parts.append(cell.text)
            text = "\n".join(parts)

        else:
            text = ""

    except Exception as e:
        text = f"[Could not read content: {e}]"

    return text[:max_chars].strip()


def categorize_by_content(file_path: Path, model='qwen2.5:7b') -> str:
    filename = file_path.name
    content = extract_text(file_path)

    if not content:
        prompt = f"""Categorize this file into exactly ONE category: {', '.join(CATEGORIES)}
Filename: {filename}
No text content available — judge by filename and extension only.
Respond with ONLY the category name."""
    else:
        prompt = f"""Categorize this file into exactly ONE category: {', '.join(CATEGORIES)}

Filename: {filename}
Content preview:
\"\"\"{content}\"\"\"

Base your decision on the ACTUAL CONTENT, not just the filename — the filename may be misleading.
Respond with ONLY the category name, nothing else."""

    response = ollama.chat(
        model=model,
        messages=[{'role': 'user', 'content': prompt}],
        options={'temperature': 0}
    )
    result = response['message']['content'].strip()
    return result if result in CATEGORIES else "Other"


def categorize_and_copy_separate(dry_run=True):
    for file in sorted(SOURCE.rglob("*")):
        if not file.is_file():
            continue

        category = categorize_by_content(file)
        dest_folder = CATEGORY_DESTINATIONS.get(category)

        if dest_folder is None:
            print(f"[SKIPPED] No destination defined for category '{category}' ({file.name})")
            continue

        dest_path = dest_folder / file.name

        if dry_run:
            print(f"[DRY RUN] {file.name} -> {category} -> {dest_path}")
        else:
            dest_folder.mkdir(parents=True, exist_ok=True)

            if dest_path.exists():
                print(f"[SKIPPED] {file.name} -> already exists at {dest_path}")
                continue

            shutil.copy2(str(file), str(dest_path))
            print(f"[COPIED] {file.name} -> {category} -> {dest_path}")


if __name__ == "__main__":
    categorize_and_copy_separate(dry_run=False)