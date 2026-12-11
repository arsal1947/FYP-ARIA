# Categorize files and then moved them into respective folders inside working project
# **What it does:** It scans every file inside `test_files` (including nested subfolders), sends each file's extracted text to the Ollama model to classify it into one of five categories (Work, Personal, Study, Finance, Other), prints a filename → category table, then **moves** (not copies) each file into a subfolder named after its category **inside the same `test_files` folder** — skipping files already in the correct folder or already present at the destination.
# **Does it use a model?** Yes — `categorize_by_content()` calls `ollama.chat(model='qwen2.5:7b', ...)` once per file, but only during the `organize_folder()` step. The results are cached, so `print_results()` and `move_files_by_category()` reuse them **without calling the model again**.
# **Key difference from the earlier versions:** This one moves files **in place** (`test_files\<Category>\`) using `shutil.move` instead of copying them to a separate Desktop destination — so it re-organizes the source folder itself rather than duplicating files elsewhere.
# **Minor bug:** The final print statement is broken — `"\n--- Dry cls" \ "run for moving files ---"` prints `--- Dry clsrun for moving files ---`. It should be a single string like `"\n--- Dry run for moving files ---"`.

import ollama
import shutil
from pathlib import Path

CATEGORIES = ["Work", "Personal", "Study", "Finance", "Other"]


def extract_text(file_path: Path, max_chars=2000) -> str:
    """Pull readable text out of a file, capped so we don't overload the model."""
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

            parts = []
            for p in doc.paragraphs:
                if p.text.strip():
                    parts.append(p.text)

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

    response = ollama.chat(model=model, messages=[{'role': 'user', 'content': prompt}], options={'temperature': 0})
    result = response['message']['content'].strip()

    # safety check: if the model returns something outside our list, treat it as "Other"
    return result if result in CATEGORIES else "Other"


def organize_folder(folder_path: str):
    """Finds every file, even nested in subfolders, and categorizes each ONE TIME."""
    folder = Path(folder_path)
    results = []

    for file in sorted(folder.rglob("*")):
        if file.is_file():
            category = categorize_by_content(file)
            results.append((file, category))

    return results


def print_results(results):
    """Just displays results — does NOT call the model again."""
    print(f"\n{'Filename':35} -> Category (based on content)")
    print("-" * 60)
    for file_path, category in results:
        print(f"{file_path.name:35} -> {category}")


def move_files_by_category(results, source_folder: str, dry_run=True):
    """Moves files using the SAME results that were already computed and printed."""
    source = Path(source_folder)

    for file_path, category in results:
        dest_folder = source / category
        dest_path = dest_folder / file_path.name

        if file_path.parent == dest_folder:
            print(f"[SKIP - already correct] {file_path.name} already in {category}/")
            continue

        if dry_run:
            print(f"[DRY RUN] Would move: {file_path} -> {dest_path}")
        else:
            dest_folder.mkdir(exist_ok=True)

            if dest_path.exists():
                print(f"[SKIPPED] {file_path.name} -> {category}/ (already exists there)")
                continue

            shutil.move(str(file_path), str(dest_path))
            print(f"[MOVED] {file_path} -> {dest_path}")


if __name__ == "__main__":
    # STEP 1: Call the model ONCE, save the answer
    results = organize_folder("test_files")

    # STEP 2: Print using that saved answer (no new model calls happen here)
    print_results(results)

    # STEP 3: Move using that SAME saved answer (no new model calls happen here either)
    print("\n--- Dry cls" \
    "run for moving files ---")
    move_files_by_category(results, "test_files", dry_run=False)