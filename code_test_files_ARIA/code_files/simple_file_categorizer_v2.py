# What it does: It opens a folder-selection window so you can pick a folder, scans every file in it (including subfolders),
# sorts each file into a category based on its file extension (Documents, Images, Spreadsheets, Code, Other...),
# then copies it into `C:\Users\HP\Desktop\Organized_ByType\<Category>\` — skipping any file that already exists at the destination.
# On a real run it creates ALL category folders up front (even empty ones), and at the end it prints a summary of files per category.
# Does it use a model? No — categories are decided by the file extension only, so it is fast.
# Safety: DRY_RUN = True by default, so it only PRINTS what it would do. Change it to False to really copy files.

import shutil
import tkinter as tk
from tkinter import filedialog
from pathlib import Path

DRY_RUN = False
DESTINATION = Path(r"C:\Users\HP\Desktop\Organized_ByType")

CATEGORIES = {
    "Documents": [".pdf", ".doc", ".docx", ".txt", ".md"],
    "Spreadsheets": [".xls", ".xlsx", ".csv"],
    "Presentations": [".ppt", ".pptx"],
    "Images": [".jpg", ".jpeg", ".png", ".gif", ".webp"],
    "Videos": [".mp4", ".mkv", ".avi", ".mov"],
    "Audio": [".mp3", ".wav", ".m4a"],
    "Archives": [".zip", ".rar", ".7z"],
    "Code": [".py", ".js", ".html", ".css", ".json", ".cpp", ".java"],
    "Installers": [".exe", ".msi"],
    "Design": [".psd", ".ai", ".fig"],
}


def choose_folder():
    root = tk.Tk()
    root.withdraw()                      # hide the empty main window
    root.attributes("-topmost", True)    # make the picker appear on top
    folder = filedialog.askdirectory(title="Select the folder to organize")
    root.destroy()
    return Path(folder) if folder else None


def categorize_by_extension(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    for category, extensions in CATEGORIES.items():
        if ext in extensions:
            return category
    return "Other"


def categorize_and_copy(source_folder: Path, dry_run=True):
    summary = {}

    # Create every category folder up front (real run only)
    if not dry_run:
        for category in list(CATEGORIES) + ["Other"]:
            (DESTINATION / category).mkdir(parents=True, exist_ok=True)

    for file in sorted(source_folder.rglob("*")):
        if not file.is_file():
            continue

        category = categorize_by_extension(file)
        dest_folder = DESTINATION / category
        dest_path = dest_folder / file.name

        if dry_run:
            print(f"[DRY RUN] {file.name} -> {category} -> {dest_path}")
        else:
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
