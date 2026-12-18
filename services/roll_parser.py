"""Short roll number recognition and bulk attendance input parser for ClassTrack."""

from datetime import date, datetime
import re

from models import Student

_DATE_LINE_RE = re.compile(r"^\s*date\s*:\s*(.+?)\s*$", re.IGNORECASE)
_MODE_LINE_RE = re.compile(r"^\s*mode\s*:\s*(present|absent)\s*$", re.IGNORECASE)
_ROLL_HEADER_RE = re.compile(r"^\s*roll\s*numbers?\s*:\s*(.*)$", re.IGNORECASE)
_REGULAR_SHORT_RE = re.compile(r"^0*(\d+)$")
_LE_SHORT_RE = re.compile(r"^LE-?0*(\d+)$", re.IGNORECASE)


def expand_short_roll_number(token: str) -> str | None:
    """
    Convert a short roll number or full roll number into its canonical full roll number.

    Rules:
    - 1..66 -> 24A31A4401..24A31A4466
    - LE-01..LE-06 (case-insensitive) -> 25A35A4401..25A35A4406
    - Full roll numbers (e.g. 24A31A4401, 25A35A4401) are returned uppercased as-is
      so the caller can validate them against the database.
    Returns None if a numeric/LE shorthand is out of valid shorthand range.
    """
    cleaned = token.strip().upper()
    if not cleaned:
        return None

    reg_match = _REGULAR_SHORT_RE.fullmatch(cleaned)
    if reg_match:
        num = int(reg_match.group(1))
        if 1 <= num <= 66:
            return f"24A31A44{num:02d}"
        return None

    le_match = _LE_SHORT_RE.fullmatch(cleaned)
    if le_match:
        num = int(le_match.group(1))
        if 1 <= num <= 6:
            return f"25A35A44{num:02d}"
        return None

    return cleaned


def _parse_flexible_date(raw: str) -> date | None:
    raw = raw.strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def parse_bulk_attendance_input(
    raw_text: str,
    students: list[dict],
    default_mode: str = "ABSENT",
) -> dict:
    """
    Parse pasted attendance text supporting optional Date/Mode headers and short roll codes.

    `students` is the list of student dicts from `get_students_for_attendance_form()`
    (source of truth from the database).
    """
    mode = default_mode.upper() if default_mode.upper() in {"PRESENT", "ABSENT"} else "ABSENT"
    parsed_date: date | None = None
    roll_lines: list[str] = []

    for line in (raw_text or "").splitlines():
        d_match = _DATE_LINE_RE.match(line)
        if d_match:
            maybe_date = _parse_flexible_date(d_match.group(1))
            if maybe_date is not None:
                parsed_date = maybe_date
            continue

        m_match = _MODE_LINE_RE.match(line)
        if m_match:
            mode = m_match.group(1).upper()
            continue

        h_match = _ROLL_HEADER_RE.match(line)
        if h_match:
            remainder = h_match.group(1).strip()
            if remainder:
                roll_lines.append(remainder)
            continue

        roll_lines.append(line)

    raw_tokens = [
        tok.strip()
        for tok in re.split(r"[\s,;]+", "\n".join(roll_lines))
        if tok.strip()
    ]

    student_by_roll = {
        str(s["roll_number"]).strip().upper(): s for s in students
    }

    seen_rolls: set[str] = set()
    matched_rolls: set[str] = set()
    duplicate_tokens: list[str] = []
    invalid_tokens: list[str] = []
    resolved_mappings: list[dict] = []

    for raw_tok in raw_tokens:
        canonical = expand_short_roll_number(raw_tok)
        if canonical is None or canonical not in student_by_roll:
            invalid_tokens.append(raw_tok)
            continue

        if canonical in seen_rolls:
            duplicate_tokens.append(f"{raw_tok} ({canonical})" if raw_tok.upper() != canonical else raw_tok)
            continue

        seen_rolls.add(canonical)
        matched_rolls.add(canonical)
        resolved_mappings.append(
            {
                "input": raw_tok,
                "roll_number": canonical,
                "full_name": student_by_roll[canonical]["full_name"],
            }
        )

    absent_ids: list[int] = []
    present_ids: list[int] = []
    preview_rows: list[dict] = []

    for st in students:
        roll = str(st["roll_number"]).strip().upper()
        is_listed = roll in matched_rolls
        if mode == "PRESENT":
            status = "PRESENT" if is_listed else "ABSENT"
        else:
            status = "ABSENT" if is_listed else "PRESENT"

        if status == "ABSENT":
            absent_ids.append(st["id"])
        else:
            present_ids.append(st["id"])

        preview_rows.append(
            {
                "id": st["id"],
                "roll_number": st["roll_number"],
                "full_name": st["full_name"],
                "status": status,
            }
        )

    total_students = len(students)
    present_count = len(present_ids)
    absent_count = len(absent_ids)
    percentage = round((present_count / total_students) * 100.0, 2) if total_students else 0.0

    return {
        "mode": mode,
        "parsed_date": parsed_date.isoformat() if parsed_date else None,
        "total_students": total_students,
        "present_count": present_count,
        "absent_count": absent_count,
        "percentage": percentage,
        "absent_ids": absent_ids,
        "present_ids": present_ids,
        "matched_count": len(matched_rolls),
        "resolved_mappings": resolved_mappings,
        "invalid_tokens": invalid_tokens,
        "duplicate_tokens": duplicate_tokens,
        "preview_rows": preview_rows,
    }


def get_active_db_students_lookup() -> dict[str, Student]:
    """Return active database students keyed by uppercase roll number."""
    return {
        s.roll_number.upper(): s
        for s in Student.query.filter_by(is_active=True).all()
    }
