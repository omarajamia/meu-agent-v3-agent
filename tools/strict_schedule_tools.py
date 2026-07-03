import json
import re
from itertools import combinations
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = BASE_DIR / "runtime_sessions"

DAY_CODE_TO_NAME = {
    "ح": "الأحد",
    "ن": "الإثنين",
    "ث": "الثلاثاء",
    "ر": "الأربعاء",
    "خ": "الخميس",
    "س": "السبت",
}


def _file(session_id: str) -> Path:
    return RUNTIME_DIR / str(session_id) / "available_courses.jsonl"


def _current_schedule_file(session_id: str) -> Path:
    return RUNTIME_DIR / str(session_id) / "current_schedule.jsonl"


def _load_jsonl(path: Path):
    rows = []
    if not path.exists():
        return rows

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    return rows


def _save_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _hours(course) -> int:
    try:
        return int(course.get("credit_hours") or course.get("hours") or 3)
    except Exception:
        return 3


def _is_registerable(course) -> bool:
    return (
        course.get("can_register") is True
        and str(course.get("section_status", "")).strip() == "مفتوحة"
        and str(course.get("student_course_status", "")).strip() == "متاحة للتسجيل"
    )


def _to_minutes(value):
    value = str(value or "").strip()
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?$", value)
    if not m:
        return None

    h = int(m.group(1))
    mi = int(m.group(2) or 0)
    return h * 60 + mi


def _parse_meetings(time_text: str):
    """
    Parses:
    [ 08:00-09:30 ] ح و خ [ 08:00-09:30 ] ن ث

    Important:
    - "و" is ignored as connector.
    - Every time block is part of the same course.
    """
    meetings = []

    pattern = r"\[\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*\]\s*([^\[]*)"

    for m in re.finditer(pattern, str(time_text or "")):
        start = _to_minutes(m.group(1))
        end = _to_minutes(m.group(2))
        raw_days = m.group(3) or ""

        if start is None or end is None:
            continue

        if end < start:
            start, end = end, start

        days = []
        for ch in raw_days:
            if ch in DAY_CODE_TO_NAME and DAY_CODE_TO_NAME[ch] not in days:
                days.append(DAY_CODE_TO_NAME[ch])

        meetings.append({
            "start": start,
            "end": end,
            "days": days,
        })

    return meetings


def _prepare(course):
    c = dict(course)
    c["credit_hours"] = _hours(c)
    c["meetings"] = _parse_meetings(c.get("time_text", ""))

    if str(c.get("doctor_name", "")).strip() == "ه ت":
        c["doctor_name"] = "اسم المدرس غير معلن حاليًا"

    return c


def _normalize_days(days):
    if not days:
        return []

    aliases = {
        "الاحد": "الأحد",
        "احد": "الأحد",
        "الأحد": "الأحد",

        "الاثنين": "الإثنين",
        "الإثنين": "الإثنين",
        "اثنين": "الإثنين",

        "الثلاثاء": "الثلاثاء",
        "ثلاثاء": "الثلاثاء",

        "الاربعاء": "الأربعاء",
        "الأربعاء": "الأربعاء",
        "اربعاء": "الأربعاء",

        "الخميس": "الخميس",
        "خميس": "الخميس",

        "السبت": "السبت",
        "سبت": "السبت",
    }

    result = []
    for day in days:
        d = aliases.get(str(day).strip(), str(day).strip())
        if d and d not in result:
            result.append(d)

    return result


def _matches_days(course, preferred_days):
    if not preferred_days:
        return True

    allowed = set(preferred_days)

    for meeting in course.get("meetings", []):
        for day in meeting.get("days", []):
            if day not in allowed:
                return False

    return True


def _matches_time(course, start_time, end_time):
    if not start_time or not end_time:
        return True

    start_limit = _to_minutes(start_time)
    end_limit = _to_minutes(end_time)

    if start_limit is None or end_limit is None:
        return True

    if end_limit < start_limit:
        end_limit += 12 * 60

    for meeting in course.get("meetings", []):
        start = meeting["start"]
        end = meeting["end"]

        # STRICT:
        # كل لقاء للمادة لازم يكون داخل الوقت المطلوب.
        if start < start_limit or end > end_limit:
            return False

    return True


def _conflict(a, b):
    for ma in a.get("meetings", []):
        days_a = set(ma.get("days", []))
        if not days_a:
            continue

        for mb in b.get("meetings", []):
            days_b = set(mb.get("days", []))
            if not days_b:
                continue

            if not days_a.intersection(days_b):
                continue

            if ma["start"] < mb["end"] and mb["start"] < ma["end"]:
                return True

    return False


def _combo_conflict(combo):
    for i in range(len(combo)):
        for j in range(i + 1, len(combo)):
            if _conflict(combo[i], combo[j]):
                return True
    return False


def _schedule_table(courses):
    lines = [
        "| # | رمز المادة | اسم المادة | الشعبة | الوقت | القاعة | الساعات | المدرس | حالة الشعبة | حالة الطالب |",
        "|---|------------|------------|--------|-------|--------|---------|--------|-------------|-------------|",
    ]

    for i, c in enumerate(courses, 1):
        lines.append(
            f"| {i} | "
            f"{c.get('course_code', '')} | "
            f"{c.get('course_name_ar', '')} | "
            f"{c.get('section_number', '')} | "
            f"{c.get('time_text', '')} | "
            f"{c.get('room', '')} | "
            f"{_hours(c)} | "
            f"{c.get('doctor_name', '')} | "
            f"{c.get('section_status', '')} | "
            f"{c.get('student_course_status', '')} |"
        )

    return "\n".join(lines)


def _available_table(courses):
    lines = [
        "| # | رمز المادة | اسم المادة | الشعبة | الوقت | القاعة | الساعات | المدرس |",
        "|---|------------|------------|--------|-------|--------|---------|--------|",
    ]

    for i, c in enumerate(courses, 1):
        lines.append(
            f"| {i} | "
            f"{c.get('course_code', '')} | "
            f"{c.get('course_name_ar', '')} | "
            f"{c.get('section_number', '')} | "
            f"{c.get('time_text', '')} | "
            f"{c.get('room', '')} | "
            f"{_hours(c)} | "
            f"{c.get('doctor_name', '')} |"
        )

    return "\n".join(lines)


def list_available_registerable_courses(session_id: str, exclude_course: str = "") -> dict:
    path = _file(session_id)

    if not path.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "قبل ما أقدر أعرض المواد المناسبة للتسجيل، لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    courses = []
    exclude_course = str(exclude_course or "").lower().strip()

    for raw in _load_jsonl(path):
        if not _is_registerable(raw):
            continue

        c = _prepare(raw)

        if exclude_course:
            joined = f"{c.get('course_code', '')} {c.get('course_name_ar', '')}".lower()
            if exclude_course in joined:
                continue

        courses.append(c)

    return {
        "status": "SUCCESS",
        "message": f"يوجد {len(courses)} مادة مناسبة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
        "courses": courses,
        "formatted_courses": _available_table(courses),
        "count": len(courses),
    }


def build_schedule_from_session_jsonl(
    session_id: str,
    preferred_days=None,
    semester: str = "الصيفي",
    desired_credit_hours=None,
    max_credit_hours=None,
    preferred_start_time=None,
    preferred_end_time=None,
    start_time=None,
    end_time=None,
    max_courses=None,
    **kwargs,
) -> dict:
    path = _file(session_id)

    if not path.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "قبل بناء الجدول لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية.",
            "schedule": [],
            "formatted_schedule": "",
            "total_credit_hours": 0,
        }

    preferred_days = _normalize_days(preferred_days)

    if not preferred_start_time:
        preferred_start_time = start_time

    if not preferred_end_time:
        preferred_end_time = end_time

    min_hours = 6
    summer_max = 12

    if desired_credit_hours is not None:
        desired_credit_hours = int(desired_credit_hours)
        if desired_credit_hours < min_hours:
            return {
                "status": "INVALID_HOURS",
                "message": "لا يمكن بناء جدول أقل من 6 ساعات في الفصل الصيفي.",
                "schedule": [],
                "formatted_schedule": "",
                "total_credit_hours": 0,
            }

        if desired_credit_hours > summer_max:
            return {
                "status": "INVALID_HOURS",
                "message": "لا يمكن بناء جدول أكثر من 12 ساعة في الفصل الصيفي.",
                "schedule": [],
                "formatted_schedule": "",
                "total_credit_hours": 0,
            }

        max_credit_hours = desired_credit_hours

    if max_credit_hours is None:
        max_credit_hours = summer_max

    max_credit_hours = min(int(max_credit_hours), summer_max)

    candidates = []

    for raw in _load_jsonl(path):
        if not _is_registerable(raw):
            continue

        c = _prepare(raw)

        if not _matches_days(c, preferred_days):
            continue

        if not _matches_time(c, preferred_start_time, preferred_end_time):
            continue

        candidates.append(c)

    if not candidates:
        return {
            "status": "NO_MATCH",
            "message": "لا يوجد مواد مناسبة للتسجيل ضمن الأيام والوقت المطلوبين. جرّب توسيع الأيام أو الوقت.",
            "schedule": [],
            "formatted_schedule": "",
            "total_credit_hours": 0,
        }

    valid = []

    for r in range(1, len(candidates) + 1):
        if max_courses is not None and r > int(max_courses):
            continue

        for combo in combinations(candidates, r):
            combo = list(combo)
            total = sum(_hours(c) for c in combo)

            if total > max_credit_hours:
                continue

            if desired_credit_hours is not None and total != desired_credit_hours:
                continue

            if desired_credit_hours is None and total < min_hours:
                continue

            if _combo_conflict(combo):
                continue

            valid.append(combo)

    if not valid:
        details = []

        if desired_credit_hours:
            details.append(f"{desired_credit_hours} ساعات")

        if preferred_days:
            details.append(f"الأيام: {', '.join(preferred_days)}")

        if preferred_start_time and preferred_end_time:
            details.append(f"الوقت: من {preferred_start_time} إلى {preferred_end_time}")

        details_text = "، ".join(details) if details else "حسب القيود الحالية"

        return {
            "status": "NO_MATCH",
            "message": (
                f"لم أجد جدولًا مناسبًا يحقق القيود التالية: {details_text}. "
                "السبب أن المواد المناسبة للتسجيل لا تكفي ضمن هذه الأيام/الأوقات أو يوجد تعارض بينها. "
                "جرّب توسيع الوقت أو اختيار أيام أكثر."
            ),
            "schedule": [],
            "formatted_schedule": "",
            "total_credit_hours": 0,
        }

    selected = max(valid, key=lambda combo: (sum(_hours(c) for c in combo), -len(combo)))
    total = sum(_hours(c) for c in selected)

    _save_jsonl(_current_schedule_file(session_id), selected)

    notes = []
    if preferred_days:
        notes.append(f"الأيام المطلوبة: {', '.join(preferred_days)}")
    if preferred_start_time and preferred_end_time:
        notes.append(f"الوقت المطلوب: من {preferred_start_time} إلى {preferred_end_time}")

    notes_text = ""
    if notes:
        notes_text = "\nتم الالتزام بالقيود التالية: " + "، ".join(notes)

    return {
        "status": "SUCCESS",
        "message": f"تم بناء جدول للفصل الصيفي يحتوي على {len(selected)} مواد بمجموع {total} ساعات معتمدة.{notes_text}",
        "schedule": selected,
        "courses": selected,
        "formatted_schedule": _schedule_table(selected),
        "total_credit_hours": total,
        "semester": "الصيفي",
        "min_credit_hours": min_hours,
        "max_credit_hours": summer_max,
    }


# =========================================================
# DAY NORMALIZATION FIX
# Handles "أحد" vs "الأحد" and similar Arabic variants.
# =========================================================

def _normalize_days(days):
    if not days:
        return []

    aliases = {
        "احد": "الأحد",
        "أحد": "الأحد",
        "الاحد": "الأحد",
        "الأحد": "الأحد",

        "اثنين": "الإثنين",
        "إثنين": "الإثنين",
        "الإثنين": "الإثنين",
        "الاثنين": "الإثنين",
        "الأثنين": "الإثنين",

        "ثلاثاء": "الثلاثاء",
        "الثلاثاء": "الثلاثاء",

        "اربعاء": "الأربعاء",
        "أربعاء": "الأربعاء",
        "الاربعاء": "الأربعاء",
        "الأربعاء": "الأربعاء",

        "خميس": "الخميس",
        "الخميس": "الخميس",

        "سبت": "السبت",
        "السبت": "السبت",
    }

    result = []

    for day in days:
        d = str(day or "").strip()
        d = aliases.get(d, d)

        if d and d not in result:
            result.append(d)

    return result


# =========================================================
# ALLOWED DAYS LOGIC FIX
# Preferred days are treated as allowed days, not mandatory days.
# Example:
# If student asks for Sunday/Tuesday/Thursday,
# a course on Sunday/Thursday only is valid.
# A course containing Monday or Wednesday is not valid.
# =========================================================

def _matches_days(course, preferred_days):
    if not preferred_days:
        return True

    allowed_days = set(preferred_days)

    for meeting in course.get("meetings", []):
        meeting_days = meeting.get("days", [])

        for day in meeting_days:
            if day not in allowed_days:
                return False

    return True


# =========================================================
# ALLOWED DAYS LOGIC FIX
# Preferred days are treated as allowed days, not mandatory days.
# Example:
# If student asks for Sunday/Tuesday/Thursday,
# a course on Sunday/Thursday only is valid.
# A course containing Monday or Wednesday is not valid.
# =========================================================

def _matches_days(course, preferred_days):
    if not preferred_days:
        return True

    allowed_days = set(preferred_days)

    for meeting in course.get("meetings", []):
        meeting_days = meeting.get("days", [])

        for day in meeting_days:
            if day not in allowed_days:
                return False

    return True
