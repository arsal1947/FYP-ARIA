# What it does:
#   Asks you for a folder path, scans every file inside it (including subfolders),
#   sorts each file into a category based on its file extension
#   (Documents, Images, Spreadsheets, Code, Other...), then copies it into
#   <Desktop>\Organized_ByType\<Category>\ — skipping any file that already exists
#   at the destination. At the end it prints a summary.
#
# Does it use a model? No — categories are decided by file extension only.
#
# Safety: DRY_RUN = True by default, so it only PRINTS what it would do.
#         Change it to False to actually copy files.

import shutil
import os
from pathlib import Path

# ─── CONFIG ────────────────────────────────────────────────────────────────
DRY_RUN = False          # True = preview only, False = actually copy files


def get_desktop() -> Path:
    """Return the user's real Desktop folder, accounting for OneDrive redirect."""
    # OneDrive often redirects the Desktop to C:\Users\<user>\OneDrive\Desktop
    onedrive = os.environ.get("OneDrive")
    if onedrive:
        candidate = Path(onedrive) / "Desktop"
        if candidate.exists():
            return candidate

    # Fallback to the standard Desktop location
    standard = Path.home() / "Desktop"
    if standard.exists():
        return standard

    # Last resort — just use home
    return Path.home()


DESTINATION = get_desktop() / "Organized_ByType"

CATEGORIES = {
    "Documents":     [".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt"],
    "Spreadsheets":  [".xls", ".xlsx", ".csv", ".ods"],
    "Presentations": [".ppt", ".pptx", ".odp"],
    "Images":        [".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"],
    "Videos":        [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv"],
    "Audio":         [".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"],
    "Archives":      [".zip", ".rar", ".7z", ".tar", ".gz"],
    "Code":          [".py", ".js", ".html", ".css", ".json", ".cpp", ".java",
                      ".c", ".h", ".ts", ".php", ".rb", ".go", ".rs", ".xml", ".yaml", ".yml"],
    "Executables":   [".exe", ".msi", ".bat", ".sh", ".cmd"],
}


# ─── HELPERS ───────────────────────────────────────────────────────────────
def categorize_by_extension(file_path: Path) -> str:
    """Return the category name for a given file based on its extension."""
    ext = file_path.suffix.lower()
    for category, extensions in CATEGORIES.items():
        if ext in extensions:
            return category
    return "Other"


def safe_copy(src: Path, dst: Path) -> tuple[bool, str]:
    """
    Copy src to dst safely.
    Returns (success: bool, message: str).
    """
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)

        if dst.exists():
            return False, "already exists"

        shutil.copy2(str(src), str(dst))
        return True, "copied"

    except PermissionError as e:
        return False, f"permission denied ({e})"
    except FileNotFoundError as e:
        return False, f"file not found ({e})"
    except OSError as e:
        return False, f"OS error ({e})"
    except Exception as e:
        return False, f"unexpected error ({type(e).__name__}: {e})"


# ─── MAIN ──────────────────────────────────────────────────────────────────
def categorize_and_copy(source_folder: Path, dry_run: bool = True):
    stats = {
        "copied": {},
        "skipped": 0,
        "failed": 0,
        "failed_details": [],
    }

    # Collect files first so we can show a count before processing
    files = [f for f in sorted(source_folder.rglob("*")) if f.is_file()]

    if not files:
        print("No files found in the source folder.")
        return stats

    print(f"Found {len(files)} file(s) to process.\n")

    if not dry_run:
        DESTINATION.mkdir(parents=True, exist_ok=True)

    for i, file in enumerate(files, 1):
        category = categorize_by_extension(file)
        dest_path = DESTINATION / category / file.name

        if dry_run:
            print(f"[{i}/{len(files)}] [DRY RUN] {file.name} -> {category}")
            stats["copied"][category] = stats["copied"].get(category, 0) + 1
            continue

        # Real mode
        success, message = safe_copy(file, dest_path)

        if success:
            print(f"[{i}/{len(files)}] [COPIED]  {file.name} -> {category}")
            stats["copied"][category] = stats["copied"].get(category, 0) + 1
        elif message == "already exists":
            print(f"[{i}/{len(files)}] [SKIPPED] {file.name} -> already at {category}/")
            stats["skipped"] += 1
        else:
            print(f"[{i}/{len(files)}] [FAILED]  {file.name} -> {message}")
            stats["failed"] += 1
            stats["failed_details"].append((file.name, message))

    # ── SUMMARY ──
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)

    if not dry_run:
        for category in list(CATEGORIES) + ["Other"]:
            (DESTINATION / category).mkdir(parents=True, exist_ok=True)

    if stats["copied"]:
        label = "would copy" if dry_run else "copied"
        for category, count in sorted(stats["copied"].items()):
            print(f"  {category:15} : {count} file(s) {label}")
    else:
        print("  No files matched any category.")

    if not dry_run:
        print(f"  {'Skipped':15} : {stats['skipped']} (already existed)")
        print(f"  {'Failed':15} : {stats['failed']}")

    total = sum(stats["copied"].values()) + stats["skipped"] + stats["failed"]
    print(f"  {'Total':15} : {total} file(s)")

    if stats["failed_details"]:
        print("\nFailed files:")
        for name, reason in stats["failed_details"]:
            print(f"  - {name}: {reason}")

    print("=" * 60)
    return stats


# ─── ENTRY POINT ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("FILE ORGANIZER BY TYPE")
    print("=" * 60)
    print(f"Mode        : {'DRY RUN (nothing will be copied)' if DRY_RUN else 'REAL COPY'}")
    print(f"Destination : {DESTINATION}")
    print("=" * 60 + "\n")

    folder_input = input("Enter the full path of the folder to organize: ").strip()

    # Remove surrounding quotes if the user pasted a quoted path
    folder_input = folder_input.strip('"').strip("'")

    if not folder_input:
        print("\nError: no path entered.")
    else:
        source_folder = Path(folder_input).expanduser()

        if not source_folder.exists():
            print(f"\nError: '{source_folder}' does not exist.")
            print("Check the path and try again.")
        elif not source_folder.is_dir():
            print(f"\nError: '{source_folder}' is not a folder.")
        else:
            print(f"\nScanning: {source_folder.resolve()}\n")
            categorize_and_copy(source_folder, dry_run=DRY_RUN)