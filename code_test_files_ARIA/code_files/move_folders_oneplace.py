# Just move already present categorized folder into one place 
# **What it does:** It loops through every **subfolder** inside `test_files` (ignoring loose files at the top level), and copies each file from those subfolders into a matching category folder under `C:\Users\HP\Desktop\Organized\<folder_name>\` — skipping files that already exist at the destination. The commented-out block would have deleted the now-empty source folders, but it's disabled.
# **Does it use a model?** **No** — there's no `ollama` import and no AI call anywhere. It just copies files based on the **folder names that already exist** (e.g. `Work`, `Personal`, etc.). The categorization was already done by a previous script; this one only relocates the results.
# **One caveat:** Despite the `[MOVED]` label in the print statements, it actually **copies** (`shutil.copy2`), leaving the originals in `test_files` intact.

import shutil
from pathlib import Path

SOURCE = Path("test_files")
DESTINATION = Path(r"C:\Users\HP\Desktop\Organized")

def move_category_folders(dry_run=True):
    DESTINATION.mkdir(parents=True, exist_ok=True)

    for item in SOURCE.iterdir():
        if item.is_dir():
            dest_folder = DESTINATION / item.name

            if dry_run:
                print(f"[DRY RUN] Would merge folder: {item} -> {dest_folder}")
            else:
                dest_folder.mkdir(exist_ok=True)

                # Move files one by one, so new files aren't blocked by an existing folder
                for file in item.iterdir():
                    if file.is_file():
                        dest_file = dest_folder / file.name
                        if dest_file.exists():
                            print(f"[SKIPPED] {file.name} -> already exists in {item.name}/")
                            continue
                        shutil.copy2(str(file), str(dest_file))
                        print(f"[MOVED] {file.name} -> {dest_folder}")

                #  # Clean up: remove the now-empty source folder
                # if not any(item.iterdir()):
                #     item.rmdir()
                #     print(f"[CLEANED] Removed empty folder: {item}")
                # else:
                #     print(f"[KEPT] {item} still has files inside — not removing")


if __name__ == "__main__":
    move_category_folders(dry_run=False)