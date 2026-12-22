"""Unit tests for scripts/reconcile_attendance.py."""

from __future__ import annotations

import pandas as pd
from openpyxl import load_workbook

from scripts import reconcile_attendance


def test_compare_attendance_classifies_all_reconciliation_outcomes():
    """Verify Match, Mismatch, Missing from OCR/DYCD, and Unmatched Roster Name."""
    date = pd.Timestamp("2026-10-21")
    roster = pd.DataFrame(
        [
            {"DYCD ID": "REG-001", "Internal Roster Name": "Adams Victoria"},
            {"DYCD ID": "REG-002", "Internal Roster Name": "Bailey Samantha"},
            {"DYCD ID": "REG-003", "Internal Roster Name": "Carter Liam"},
            {"DYCD ID": "REG-004", "Internal Roster Name": "Davis Noah"},
        ]
    )
    dycd = pd.DataFrame(
        [
            {"Date": date, "DYCD ID": "REG-001", "DYCD Name": "Victoria Adams", "DYCD Attendance": "Present"},
            {"Date": date, "DYCD ID": "REG-002", "DYCD Name": "Samantha Bailey", "DYCD Attendance": "Absent"},
            {"Date": date, "DYCD ID": "REG-003", "DYCD Name": "Liam Carter", "DYCD Attendance": "Present"},
        ]
    )
    ocr = pd.DataFrame(
        [
            {
                "Date": date,
                "OCR Raw": "| Adams, Victoria",
                "Attendance Status": "Present",
                "Matched Name": "Adams Victoria",
                "Matched Score": 100,
                "Flag": "Strong Match",
            },
            {
                "Date": date,
                "OCR Raw": "| Bailey, Samantha",
                "Attendance Status": "Present",
                "Matched Name": "Bailey Samantha",
                "Matched Score": 100,
                "Flag": "Strong Match",
            },
            {
                "Date": date,
                "OCR Raw": "| Davis, Noah",
                "Attendance Status": "Present",
                "Matched Name": "Davis Noah",
                "Matched Score": 100,
                "Flag": "Strong Match",
            },
            {
                "Date": date,
                "OCR Raw": "| Unknown, Student",
                "Attendance Status": "Present",
                "Matched Name": "Unknown Student",
                "Matched Score": 0,
                "Flag": "NEED MANUAL ENTRY",
            },
        ]
    )

    results = reconcile_attendance.compare_attendance(dycd, ocr, roster)
    by_name = {
        (row["DYCD ID"] if pd.notna(row["DYCD ID"]) else row["OCR Matched Name"]): row["Result"]
        for _, row in results.iterrows()
    }

    assert by_name == {
        "REG-001": "Match",
        "REG-002": "Attendance Mismatch",
        "REG-003": "Missing from OCR",
        "REG-004": "Missing from DYCD",
        "Unknown Student": "Unmatched Roster Name",
    }


def test_write_reconciliation_report_creates_three_formatted_sheets(tmp_path):
    """Verify All Results, Issues, and Summary worksheets are written."""
    date = pd.Timestamp("2026-10-21")
    results = pd.DataFrame(
        [
            {
                "Date": date,
                "DYCD ID": "REG-001",
                "DYCD Name": "Victoria Adams",
                "Internal Roster Name": "Adams Victoria",
                "OCR Matched Name": "Adams Victoria",
                "OCR Raw": "| Adams, Victoria",
                "DYCD Attendance": "Present",
                "OCR Attendance": "Present",
                "Result": "Match",
                "Roster Merge Status": "both",
                "Attendance Merge Status": "both",
                "Matched Score": 100,
                "OCR Flag": "Strong Match",
            },
            {
                "Date": date,
                "DYCD ID": "REG-002",
                "DYCD Name": "Samantha Bailey",
                "Internal Roster Name": "Bailey Samantha",
                "OCR Matched Name": "Bailey Samantha",
                "OCR Raw": "| Bailey, Samantha",
                "DYCD Attendance": "Absent",
                "OCR Attendance": "Present",
                "Result": "Attendance Mismatch",
                "Roster Merge Status": "both",
                "Attendance Merge Status": "both",
                "Matched Score": 100,
                "OCR Flag": "Strong Match",
            },
        ]
    )

    output_path = tmp_path / "reconciliation.xlsx"
    reconcile_attendance.write_reconciliation_report(results, output_path)

    wb = load_workbook(output_path, read_only=True)
    assert wb.sheetnames == ["All Results", "Issues", "Summary"]
    assert wb["All Results"].max_row == 3
    assert wb["Issues"].max_row == 2
