import re
from pathlib import Path

_package_root = Path(__file__).resolve().parents[3]
if _package_root.name == "src":
    _package_root = _package_root.parent
ROSTER_PATH = _package_root / "data" / "attendance_scans" / "SONYC1"/ "SONYC1_Roster.txt"

def build_roster(roster_path: Path = ROSTER_PATH) -> list[str]:
    student_roster: list[str] = []

    with open(roster_path, 'r', encoding='utf-8') as file:
        for line in file:
            # remove all commas & newline chars
            cleaned_name = re.sub(r'[\n\r,]', '', line)
            student_roster.append(cleaned_name.strip())

    return student_roster