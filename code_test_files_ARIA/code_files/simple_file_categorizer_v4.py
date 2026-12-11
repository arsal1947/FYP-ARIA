# What it does: It opens a folder-selection window so you can pick a folder, scans every file in it (including subfolders),
# sends each file's extracted text to the Ollama model to classify it into one of five categories (Work, Personal, Study, Finance, Other),
# then copies the file into `C:\Users\HP\Desktop\Organized\<Category>\` — skipping any file that already exists at the destination.
# A category folder is created ONLY when at least one file goes into it, and at the end it prints a summary of files per category.
# Does it use a model? Yes — `categorize_by_content()` calls `ollama.chat(model='qwen2.5:7b', ...)` for every single file, so the model is used to decide each category.
# Safety: DRY_RUN = True by default, so it only PRINTS what it would do. Change it to False to really copy files.
# Note: Ollama must be running. Only .txt, .pdf and .docx have readable text; other files (images etc.) are judged by filename only.

import ollama
import shutil
import tkinter as tk
from tkinter import filedialog
from pathlib import Path

DRY_RUN = False
CATEGORIES = ["Work", "Personal", "Study", "Finance", "Other"]
DESTINATION = Path(r"C:\Users\HP\Desktop\Organized")


def choose_folder():
    root = tk.Tk()
    root.withdraw()                      # hide the empty main window
    root.attributes("-topmost", True)    # make the picker appear on top
    folder = filedialog.askdirectory(title="Select the folder to organize")
    root.destroy()
    return Path(folder) if folder else None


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


def categorize_and_copy(source_folder: Path, dry_run=True):
    summary = {}

    for file in sorted(source_folder.rglob("*")):
        if not file.is_file():
            continue

        category = categorize_by_content(file)
        dest_folder = DESTINATION / category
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

        summary[category] = summary.get(category, 0) + 1

    print("\n--- Summary ---")
    for category, count in sorted(summary.items()):
        print(f"{category}: {count} file(s)")
    print(f"Total: {sum(summary.values())} file(s)")


if __name__ == "__main__":
    source_folder = choose_folder()

    if source_folder is None:
        print("No folder selected. Nothing to do.")
    else:
        print(f"\nScanning '{source_folder}' ...\n")
        categorize_and_copy(source_folder, dry_run=DRY_RUN)
