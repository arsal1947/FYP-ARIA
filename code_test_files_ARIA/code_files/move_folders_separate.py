# Just move already present categorized folder into separate places 
# **What it does:** It loops through every **subfolder** inside `test_files` (skipping loose files at the top level), treats each subfolder's name as a category, and copies each file from that subfolder into its **own dedicated Desktop folder** as defined in `CATEGORY_DESTINATIONS` (e.g. `WorkFiles`, `PersonalFiles`, `StudyMaterial`, `FinanceDocs`, `Misc`) — skipping files that already exist at the destination.
# **Does it use a model?** **No** — there's no `ollama` import and no AI call. It only relocates files based on **folder names that already exist** (created by a previous categorization script).
# **Difference from the previous version:** Instead of merging all categories into one parent folder (`Organized\<Category>\`), this one sends each category to a **separate top-level Desktop folder** via the `CATEGORY_DESTINATIONS` dictionary — and it **skips** any subfolder whose name isn't in that dictionary.
# **Same caveat as before:** Despite the `[MOVED]` labels, it actually **copies** (`shutil.copy2`), leaving the originals in `test_files` intact. The cleanup block that would delete the empty source folders is commented out.

import shutil
from pathlib import Path

SOURCE = Path("test_files")

# Set each category's own separate destination here
CATEGORY_DESTINATIONS = {
    "Work": Path(r"C:\Users\HP\Desktop\WorkFiles"),
    "Personal": Path(r"C:\Users\HP\Desktop\PersonalFiles"),
    "Study": Path(r"C:\Users\HP\Desktop\StudyMaterial"),
    "Finance": Path(r"C:\Users\HP\Desktop\FinanceDocs"),
    "Other": Path(r"C:\Users\HP\Desktop\Misc"),
}


def move_to_separate_destinations(dry_run=True):
    for item in SOURCE.iterdir():
        if not item.is_dir():
            continue   # skip loose files sitting directly in test_files

        category = item.name
        dest_folder = CATEGORY_DESTINATIONS.get(category)

        if dest_folder is None:
            print(f"[SKIPPED] No destination defined for category '{category}'")
            continue

        if dry_run:
            print(f"[DRY RUN] Would merge folder: {item} -> {dest_folder}")
        else:
            dest_folder.mkdir(parents=True, exist_ok=True)

            for file in item.iterdir():
                if file.is_file():
                    dest_file = dest_folder / file.name
                    if dest_file.exists():
                        print(f"[SKIPPED] {file.name} -> already exists in {dest_folder}")
                        continue
                    shutil.copy2(str(file), str(dest_file))
                    print(f"[MOVED] {file.name} -> {dest_folder}")

            # # Clean up the now-empty category folder in test_files
            # if not any(item.iterdir()):
            #     item.rmdir()
            #     print(f"[CLEANED] Removed empty folder: {item}")
            # else:
            #     print(f"[KEPT] {item} still has files inside — not removing")


if __name__ == "__main__":
    move_to_separate_destinations(dry_run=False)