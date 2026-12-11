# What it does: It scans every file in a folder (including subfolders), sends each file's extracted text to the Ollama model to classify it into one of five categories (Work, Personal, Study, Finance, Other), 
# then copies the file into `C:\Users\HP\Desktop\Organized\<Category>\` — skipping any file that already exists at the destination.
# Does it use a model? Yes — `categorize_by_content()` calls `ollama.chat(model='qwen2.5:7b', ...)` for every single file, so the model is used to decide each category.

import ollama
import shutil
from pathlib import Path

CATEGORIES = ["Work", "Personal", "Study", "Finance", "Other"]
DESTINATION = Path(r"C:\Users\HP\Desktop\Organized")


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


if __name__ == "__main__":
    folder_input = input("Enter the full path of the folder to organize: ").strip()
    source_folder = Path(folder_input)

    if not source_folder.exists():
        print(f"Error: '{source_folder}' does not exist. Check the path and try again.")
    elif not source_folder.is_dir():
        print(f"Error: '{source_folder}' is not a folder.")
    else:
        print(f"\nScanning '{source_folder}' ...\n")
        categorize_and_copy(source_folder, dry_run=False)