"""
Schedule Tools — build and modify student schedules from session JSONL only.
No database. No prerequisites check by the tool.
The scraper/session JSONL is the single source of truth.

Semester rules:
- الصيفي: 6 إلى 12 ساعة
- الفصل الأول: 12 إلى 18 ساعة
- الفصل الثاني: 12 إلى 18 ساعة
"""

from __future__ import annotations

import re
from typing import Any

from tools.session_file_store import (
    load_available_courses,
    load_current_schedule,
    save_current_schedule,
)


DAY_ALIASES: dict[str, str] = {
    "sunday": "ح",
    "sun": "ح",
    "الأحد": "ح",
    "الاحد": "ح",
    "احد": "ح",
    "ح": "ح",

    "monday": "ن",
    "mon": "ن",
    "الاثنين": "ن",
    "اثنين": "ن",
    "ن": "ن",

    "tuesday": "ث",
    "tue": "ث",
    "الثلاثاء": "ث",
    "ثلاثاء": "ث",
    "ث": "ث",

    "wednesday": "ر",
    "wed": "ر",
    "الأربعاء": "ر",
    "الاربعاء": "ر",
    "اربعاء": "ر",
    "أربعاء": "ر",
    "ر": "ر",

    "thursday": "خ",
    "thu": "خ",
    "الخميس": "خ",
    "خميس": "خ",
    "خ": "خ",

    "saturday": "س",
    "sat": "س",
    "السبت": "س",
    "سبت": "س",
    "س": "س",
}

DAY_NAMES: dict[str, str] = {
    "ح": "الأحد",
    "ن": "الاثنين",
    "ث": "الثلاثاء",
    "ر": "الأربعاء",
    "خ": "الخميس",
    "س": "السبت",
}


def _normalize_day(raw: str) -> str:
    raw = (raw or "").strip().lower()
    return DAY_ALIASES.get(raw, raw)


def _get_code(course: dict) -> str:
    return str(course.get("course_code") or course.get("code") or "").strip()


def _get_name(course: dict) -> str:
    return str(
        course.get("course_name_ar")
        or course.get("course_name")
        or course.get("name")
        or ""
    ).strip()


def _get_section(course: dict) -> str:
    return str(course.get("section_number") or course.get("section") or "").strip()


def _get_time(course: dict) -> str:
    return str(course.get("time_text") or course.get("time") or "").strip()


def _get_room(course: dict) -> str:
    return str(course.get("room") or "").strip()


def _get_status(course: dict) -> str:
    return str(
        course.get("section_status")
        or course.get("status")
        or ""
    ).strip()


def _get_student_course_status(course: dict) -> str:
    return str(course.get("student_course_status") or "").strip()


def _get_reason(course: dict) -> str:
    return str(course.get("reason") or course.get("details") or "").strip()


def _get_prerequisite(course: dict) -> str:
    return str(
        course.get("prerequisite")
        or course.get("prerequisite_code")
        or course.get("prerequisite_text")
        or ""
    ).strip()


def _get_credit_hours(course: dict) -> int:
    try:
        return int(course.get("credit_hours") or 3)
    except Exception:
        return 3


def _get_semester_limits(semester: str) -> tuple[int, int]:
    """
    يرجع الحد الأدنى والأعلى للساعات حسب الفصل.

    الصيفي: 6 إلى 12 ساعة
    الفصل الأول: 12 إلى 18 ساعة
    الفصل الثاني: 12 إلى 18 ساعة
    """

    semester_text = (semester or "").strip().lower()

    summer_names = [
        "الصيفي",
        "صيفي",
        "summer",
        "summer semester",
    ]

    first_names = [
        "الأول",
        "الاول",
        "الفصل الأول",
        "الفصل الاول",
        "first",
        "first semester",
    ]

    second_names = [
        "الثاني",
        "الفصل الثاني",
        "second",
        "second semester",
    ]

    if semester_text in summer_names:
        return 6, 12

    if semester_text in first_names:
        return 12, 18

    if semester_text in second_names:
        return 12, 18

    # الافتراضي هو الصيفي
    return 6, 12


def _is_registerable(course: dict) -> bool:
    """
    يعتمد على حالة البوابة فقط.
    لا يحسب المتطلبات السابقة.

    المادة مسموحة فقط إذا:
    - can_register = True
    أو:
    - section_status = مفتوحة
    - student_course_status = متاحة للتسجيل
    """

    can_register = course.get("can_register")

    if can_register is True:
        return True

    if isinstance(can_register, str) and can_register.strip().lower() in ["true", "1", "yes"]:
        return True

    section_status = _get_status(course)
    student_status = _get_student_course_status(course)

    return (
        section_status == "مفتوحة"
        and student_status == "متاحة للتسجيل"
    )


def _course_matches_keyword(course: dict, keyword: str) -> bool:
    kw = (keyword or "").strip().lower()
    if not kw:
        return False

    fields = [
        _get_code(course),
        _get_name(course),
        _get_section(course),
        _get_time(course),
        _get_room(course),
        _get_status(course),
        _get_student_course_status(course),
        _get_reason(course),
        _get_prerequisite(course),
        str(course.get("doctor_name") or ""),
        str(course.get("notes") or ""),
        str(course.get("details") or ""),
    ]

    return any(kw in str(v).lower() for v in fields)


def _to_minutes(hour: str, minute: str) -> int:
    return int(hour) * 60 + int(minute)


def _parse_time_blocks(time_text: str) -> list[dict[str, Any]]:
    """
    يحلل فورمات الوقت الجديد.

    مثال:
    [ 08:00-09:30 ] ح و خ [ 10:30-13:00 ] ح خ

    ملاحظة:
    حرف "و" يعتبر حرف عطف وليس يوم.
    """

    text = (time_text or "").strip()
    if not text:
        return []

    pattern = r"\[\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*\]\s*([^\[]*)"

    blocks: list[dict[str, Any]] = []

    for match in re.finditer(pattern, text):
        sh, sm, eh, em, days_text = match.groups()

        start = _to_minutes(sh, sm)
        end = _to_minutes(eh, em)

        if start >= end:
            continue

        days: list[str] = []

        for part in days_text.strip().split():
            day = _normalize_day(part)

            if day == "و":
                continue

            if day in DAY_NAMES and day not in days:
                days.append(day)

        if days:
            blocks.append({
                "days": days,
                "start": start,
                "end": end,
            })

    return blocks


def _parse_days(time_text: str) -> list[str]:
    days: list[str] = []

    for block in _parse_time_blocks(time_text):
        for day in block["days"]:
            if day not in days:
                days.append(day)

    return days


def _parse_time_range(time_text: str) -> tuple[int | None, int | None]:
    blocks = _parse_time_blocks(time_text)

    if not blocks:
        return None, None

    return blocks[0]["start"], blocks[0]["end"]


def _overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return max(a_start, b_start) < min(a_end, b_end)


def _has_time_conflict(schedule: list[dict], candidate: dict) -> bool:
    candidate_blocks = _parse_time_blocks(_get_time(candidate))

    if not candidate_blocks:
        return False

    for existing in schedule:
        existing_blocks = _parse_time_blocks(_get_time(existing))

        for cand_block in candidate_blocks:
            for ex_block in existing_blocks:
                cand_days = set(cand_block["days"])
                ex_days = set(ex_block["days"])

                if not (cand_days & ex_days):
                    continue

                if _overlap(
                    cand_block["start"],
                    cand_block["end"],
                    ex_block["start"],
                    ex_block["end"],
                ):
                    return True

    return False


def _matches_preferred_days(course: dict, preferred_days: list[str]) -> bool:
    if not preferred_days:
        return True

    preferred = {_normalize_day(d) for d in preferred_days}
    course_days = set(_parse_days(_get_time(course)))

    return bool(course_days & preferred)


def _format_course(course: dict, index: int | None = None) -> str:
    prefix = f"{index}. " if index is not None else ""

    code = _get_code(course)
    name = _get_name(course)
    section = _get_section(course)
    time = _get_time(course)
    room = _get_room(course)
    section_status = _get_status(course)
    student_status = _get_student_course_status(course)
    credit_hours = _get_credit_hours(course)
    reason = _get_reason(course)

    line = (
        f"{prefix}{code} - {name}\n"
        f"   الشعبة: {section}\n"
        f"   الوقت: {time}\n"
        f"   القاعة: {room}\n"
        f"   الساعات: {credit_hours}\n"
        f"   حالة الشعبة: {section_status}\n"
        f"   حالة الطالب: {student_status}"
    )

    if reason and reason != "--":
        line += f"\n   الملاحظة: {reason}"

    return line


def _score_course(course: dict, preferred_days: list[str], wanted_courses: list[str]) -> int:
    score = 0

    if _is_registerable(course):
        score += 100

    if preferred_days and _matches_preferred_days(course, preferred_days):
        score += 25

    if wanted_courses and any(_course_matches_keyword(course, w) for w in wanted_courses):
        score += 40

    start, end = _parse_time_range(_get_time(course))
    if start is not None and end is not None:
        score += 10

    if _get_credit_hours(course) == 3:
        score += 5

    return score


def _total_credit_hours(schedule: list[dict]) -> int:
    return sum(_get_credit_hours(course) for course in schedule)


def build_schedule_from_session_jsonl(
    session_id: str,
    preferred_days: list[str] | None = None,
    wanted_courses: list[str] | None = None,
    excluded_courses: list[str] | None = None,
    max_courses: int | None = None,
    semester: str = "الصيفي",
    min_credit_hours: int | None = None,
    max_credit_hours: int | None = None,
) -> dict[str, Any]:
    courses = load_available_courses(session_id)

    default_min_hours, default_max_hours = _get_semester_limits(semester)

    if min_credit_hours is None:
        min_credit_hours = default_min_hours

    if max_credit_hours is None:
        max_credit_hours = default_max_hours

    if max_courses is None:
        max_courses = max_credit_hours // 3

    if not courses:
        return {
            "status": "NO_COURSES",
            "message": "لا توجد مواد في ملف الجلسة. اضغط زر جلب المواد المتاحة أولاً أو استخدم demo mode.",
            "schedule": [],
            "semester": semester,
            "min_credit_hours": min_credit_hours,
            "max_credit_hours": max_credit_hours,
        }

    preferred_days = [_normalize_day(d) for d in (preferred_days or [])]
    wanted_courses = [
        (x or "").strip().lower()
        for x in (wanted_courses or [])
        if (x or "").strip()
    ]
    excluded_courses = [
        (x or "").strip().lower()
        for x in (excluded_courses or [])
        if (x or "").strip()
    ]

    registerable_courses = [c for c in courses if _is_registerable(c)]
    unavailable_courses = [c for c in courses if not _is_registerable(c)]

    pool: list[dict] = []

    for course in registerable_courses:
        if any(_course_matches_keyword(course, ex) for ex in excluded_courses):
            continue
        pool.append(course)

    if preferred_days:
        day_pool = [c for c in pool if _matches_preferred_days(c, preferred_days)]
        if day_pool:
            pool = day_pool

    pool = sorted(
        pool,
        key=lambda c: _score_course(c, preferred_days, wanted_courses),
        reverse=True,
    )

    schedule: list[dict] = []
    used_codes: set[str] = set()
    total_hours = 0

    for course in pool:
        if len(schedule) >= max_courses:
            break

        code = _get_code(course)
        credit_hours = _get_credit_hours(course)

        if total_hours + credit_hours > max_credit_hours:
            continue

        if code and code in used_codes:
            continue

        if _has_time_conflict(schedule, course):
            continue

        schedule.append(course)
        total_hours += credit_hours

        if code:
            used_codes.add(code)

    if not schedule:
        return {
            "status": "NO_MATCH",
            "message": (
                f"لم أجد جدول مناسب من المواد القابلة للتسجيل حسب الشروط المطلوبة. "
                f"الفصل: {semester}. الحد المسموح: من {min_credit_hours} إلى {max_credit_hours} ساعة."
            ),
            "schedule": [],
            "semester": semester,
            "min_credit_hours": min_credit_hours,
            "max_credit_hours": max_credit_hours,
            "registerable_courses_count": len(registerable_courses),
            "unavailable_courses_count": len(unavailable_courses),
        }

    if total_hours < min_credit_hours:
        save_current_schedule(session_id, schedule)

        return {
            "status": "BELOW_MIN_CREDIT_HOURS",
            "message": (
                f"تم العثور على جدول بساعاته {total_hours} فقط، "
                f"وهذا أقل من الحد الأدنى للفصل {semester}. "
                f"الحد المسموح هو من {min_credit_hours} إلى {max_credit_hours} ساعة. "
                f"جرّب تخفيف شروط الأيام أو الأوقات."
            ),
            "schedule": schedule,
            "courses_count": len(schedule),
            "total_credit_hours": total_hours,
            "semester": semester,
            "min_credit_hours": min_credit_hours,
            "max_credit_hours": max_credit_hours,
            "registerable_courses_count": len(registerable_courses),
            "unavailable_courses_count": len(unavailable_courses),
            "formatted_schedule": "\n\n".join(
                _format_course(c, i)
                for i, c in enumerate(schedule, start=1)
            ),
        }

    save_current_schedule(session_id, schedule)

    return {
        "status": "OK",
        "message": (
            f"تم بناء جدول للفصل {semester} يحتوي على {len(schedule)} مادة "
            f"بمجموع {total_hours} ساعة. "
            f"الحد المسموح هو من {min_credit_hours} إلى {max_credit_hours} ساعة."
        ),
        "schedule": schedule,
        "courses_count": len(schedule),
        "total_credit_hours": total_hours,
        "semester": semester,
        "min_credit_hours": min_credit_hours,
        "max_credit_hours": max_credit_hours,
        "registerable_courses_count": len(registerable_courses),
        "unavailable_courses_count": len(unavailable_courses),
        "formatted_schedule": "\n\n".join(
            _format_course(c, i)
            for i, c in enumerate(schedule, start=1)
        ),
    }


def remove_course_from_current_schedule(
    session_id: str,
    remove_course: str,
) -> dict[str, Any]:
    schedule = load_current_schedule(session_id)

    if not schedule:
        return {
            "status": "NO_SCHEDULE",
            "message": "لا يوجد جدول حالي. اطلب أولاً بناء جدول.",
            "schedule": [],
        }

    keyword = (remove_course or "").strip().lower()

    to_remove = None

    for course in schedule:
        if _course_matches_keyword(course, keyword):
            to_remove = course
            break

    if not to_remove:
        return {
            "status": "COURSE_NOT_FOUND",
            "message": f"لم أجد مادة تطابق '{remove_course}' في جدولك الحالي.",
            "schedule": schedule,
            "formatted_schedule": "\n\n".join(
                _format_course(c, i)
                for i, c in enumerate(schedule, start=1)
            ),
        }

    new_schedule = [c for c in schedule if c is not to_remove]
    save_current_schedule(session_id, new_schedule)

    return {
        "status": "OK",
        "message": f"تم حذف {_get_code(to_remove)} - {_get_name(to_remove)} من جدولك.",
        "removed": to_remove,
        "schedule": new_schedule,
        "formatted_schedule": "\n\n".join(
            _format_course(c, i)
            for i, c in enumerate(new_schedule, start=1)
        ),
    }


def replace_course_from_session_jsonl(
    session_id: str,
    remove_course: str,
    preferred_replacement_keywords: list[str] | None = None,
) -> dict[str, Any]:
    schedule = load_current_schedule(session_id)

    if not schedule:
        return {
            "status": "NO_SCHEDULE",
            "message": "لا يوجد جدول حالي. اطلب أولاً بناء جدول.",
            "schedule": [],
        }

    keyword = (remove_course or "").strip().lower()

    to_remove = None

    for course in schedule:
        if _course_matches_keyword(course, keyword):
            to_remove = course
            break

    if not to_remove:
        return {
            "status": "COURSE_NOT_FOUND",
            "message": f"لم أجد مادة تطابق '{remove_course}' في جدولك الحالي.",
            "schedule": schedule,
            "formatted_schedule": "\n\n".join(
                _format_course(c, i)
                for i, c in enumerate(schedule, start=1)
            ),
        }

    new_schedule = [c for c in schedule if c is not to_remove]
    available_courses = load_available_courses(session_id)

    current_codes = {_get_code(c) for c in new_schedule}
    preferred_kws = [
        (x or "").strip().lower()
        for x in (preferred_replacement_keywords or [])
        if (x or "").strip()
    ]

    candidates: list[dict] = []

    for course in available_courses:
        code = _get_code(course)

        if not _is_registerable(course):
            continue

        if code and code in current_codes:
            continue

        if code and code == _get_code(to_remove):
            continue

        if _has_time_conflict(new_schedule, course):
            continue

        candidates.append(course)

    if preferred_kws:
        preferred_candidates = [
            c for c in candidates
            if any(_course_matches_keyword(c, kw) for kw in preferred_kws)
        ]

        if preferred_candidates:
            candidates = preferred_candidates

    if not candidates:
        save_current_schedule(session_id, new_schedule)

        return {
            "status": "NO_REPLACEMENT",
            "message": f"تم حذف {_get_name(to_remove)}، لكن لم أجد بديل مناسب من المواد المتاحة للتسجيل بدون تعارض.",
            "removed": to_remove,
            "schedule": new_schedule,
            "formatted_schedule": "\n\n".join(
                _format_course(c, i)
                for i, c in enumerate(new_schedule, start=1)
            ),
        }

    replacement = sorted(
        candidates,
        key=lambda c: _score_course(c, [], preferred_kws),
        reverse=True,
    )[0]

    new_schedule.append(replacement)
    save_current_schedule(session_id, new_schedule)

    return {
        "status": "OK",
        "message": f"تم استبدال {_get_code(to_remove)} - {_get_name(to_remove)} بـ {_get_code(replacement)} - {_get_name(replacement)}.",
        "removed": to_remove,
        "added": replacement,
        "schedule": new_schedule,
        "formatted_schedule": "\n\n".join(
            _format_course(c, i)
            for i, c in enumerate(new_schedule, start=1)
        ),
    }

def list_available_registerable_courses(session_id: str, exclude_course: str = "") -> dict:
    """
    List only courses that the student can currently register.
    Uses runtime_sessions/<session_id>/available_courses.jsonl.
    This does not build a schedule.
    """

    import json
    from pathlib import Path

    base_dir = Path(__file__).resolve().parent.parent
    courses_file = base_dir / "runtime_sessions" / session_id / "available_courses.jsonl"

    if not courses_file.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "لا يوجد ملف مواد متاحة لهذه الجلسة. حمّل المواد أولًا.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    exclude_course = (exclude_course or "").strip().lower()
    courses = []

    with courses_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            course = json.loads(line)

            course_code = str(course.get("course_code", "")).strip()
            course_name = str(course.get("course_name_ar", "")).strip()
            section_status = str(course.get("section_status", "")).strip()
            student_status = str(course.get("student_course_status", "")).strip()
            can_register = course.get("can_register") is True

            if not can_register:
                continue

            if section_status != "مفتوحة":
                continue

            if student_status != "متاحة للتسجيل":
                continue

            if exclude_course:
                combined = f"{course_code} {course_name}".lower()
                if exclude_course in combined:
                    continue

            doctor_name = str(course.get("doctor_name", "")).strip()
            if doctor_name == "ه ت":
                doctor_name = "اسم المدرس غير معلن حاليًا"

            courses.append({
                "course_code": course_code,
                "course_name_ar": course_name,
                "section_number": course.get("section_number", ""),
                "time_text": course.get("time_text", ""),
                "room": course.get("room", ""),
                "credit_hours": course.get("credit_hours", course.get("hours", 3)),
                "doctor_name": doctor_name,
                "section_status": section_status,
                "student_course_status": student_status,
            })

    if not courses:
        return {
            "status": "NO_REGISTERABLE_COURSES",
            "message": "لا توجد مواد متاحة للتسجيل حاليًا حسب ملف الطالب.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    table_lines = [
        "| # | رمز المادة | اسم المادة | الشعبة | الوقت | القاعة | الساعات | المدرس |",
        "|---|------------|------------|--------|-------|--------|---------|--------|",
    ]

    for idx, c in enumerate(courses, start=1):
        table_lines.append(
            f"| {idx} | {c['course_code']} | {c['course_name_ar']} | "
            f"{c['section_number']} | {c['time_text']} | {c['room']} | "
            f"{c['credit_hours']} | {c['doctor_name']} |"
        )

    formatted_courses = "\n".join(table_lines)

    return {
        "status": "SUCCESS",
        "message": f"يوجد {len(courses)} مادة متاحة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
        "courses": courses,
        "formatted_courses": formatted_courses,
        "count": len(courses),
    }


def list_available_registerable_courses(session_id: str, exclude_course: str = "") -> dict:
    """
    Strictly list only courses available for THIS student based on:
    - study plan
    - completed courses
    - portal/mock academic status

    Source:
    runtime_sessions/<session_id>/available_courses.jsonl

    This function must NOT return all university courses.
    It returns only:
    can_register=True
    section_status="مفتوحة"
    student_course_status="متاحة للتسجيل"
    """

    import json
    from pathlib import Path

    base_dir = Path(__file__).resolve().parent.parent
    courses_file = base_dir / "runtime_sessions" / session_id / "available_courses.jsonl"

    if not courses_file.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "قبل ما أقدر أعرض المواد المناسبة للتسجيل، لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    exclude_course = (exclude_course or "").strip().lower()
    courses = []

    with courses_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            course = json.loads(line)

            course_code = str(course.get("course_code", "")).strip()
            course_name = str(course.get("course_name_ar", "")).strip()
            section_status = str(course.get("section_status", "")).strip()
            student_status = str(course.get("student_course_status", "")).strip()
            can_register = course.get("can_register") is True

            if not can_register:
                continue
            if section_status != "مفتوحة":
                continue
            if student_status != "متاحة للتسجيل":
                continue

            if exclude_course:
                combined = f"{course_code} {course_name}".lower()
                if exclude_course in combined:
                    continue

            doctor_name = str(course.get("doctor_name", "")).strip()
            if doctor_name == "ه ت":
                doctor_name = "اسم المدرس غير معلن حاليًا"

            courses.append({
                "course_code": course_code,
                "course_name_ar": course_name,
                "section_number": course.get("section_number", ""),
                "time_text": course.get("time_text", ""),
                "room": course.get("room", ""),
                "credit_hours": course.get("credit_hours", course.get("hours", 3)),
                "doctor_name": doctor_name,
                "section_status": section_status,
                "student_course_status": student_status,
            })

    if not courses:
        return {
            "status": "NO_REGISTERABLE_COURSES",
            "message": "لا توجد مواد متاحة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    table_lines = [
        "| # | رمز المادة | اسم المادة | الشعبة | الوقت | القاعة | الساعات | المدرس |",
        "|---|------------|------------|--------|-------|--------|---------|--------|",
    ]

    for idx, c in enumerate(courses, start=1):
        table_lines.append(
            f"| {idx} | {c['course_code']} | {c['course_name_ar']} | "
            f"{c['section_number']} | {c['time_text']} | {c['room']} | "
            f"{c['credit_hours']} | {c['doctor_name']} |"
        )

    return {
        "status": "SUCCESS",
        "message": f"يوجد {len(courses)} مادة مناسبة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
        "courses": courses,
        "formatted_courses": "\n".join(table_lines),
        "count": len(courses),
    }


def list_available_registerable_courses(session_id: str, exclude_course: str = "") -> dict:
    """
    Strictly list only courses available for THIS student based on:
    - study plan
    - completed courses
    - portal/mock academic status

    Source:
    runtime_sessions/<session_id>/available_courses.jsonl

    This function must NOT return all university courses.
    It returns only:
    can_register=True
    section_status="مفتوحة"
    student_course_status="متاحة للتسجيل"
    """

    import json
    from pathlib import Path

    base_dir = Path(__file__).resolve().parent.parent
    courses_file = base_dir / "runtime_sessions" / session_id / "available_courses.jsonl"

    if not courses_file.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "قبل ما أقدر أعرض المواد المناسبة للتسجيل، لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    exclude_course = (exclude_course or "").strip().lower()
    courses = []

    with courses_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            course = json.loads(line)

            course_code = str(course.get("course_code", "")).strip()
            course_name = str(course.get("course_name_ar", "")).strip()
            section_status = str(course.get("section_status", "")).strip()
            student_status = str(course.get("student_course_status", "")).strip()
            can_register = course.get("can_register") is True

            if not can_register:
                continue
            if section_status != "مفتوحة":
                continue
            if student_status != "متاحة للتسجيل":
                continue

            if exclude_course:
                combined = f"{course_code} {course_name}".lower()
                if exclude_course in combined:
                    continue

            doctor_name = str(course.get("doctor_name", "")).strip()
            if doctor_name == "ه ت":
                doctor_name = "اسم المدرس غير معلن حاليًا"

            courses.append({
                "course_code": course_code,
                "course_name_ar": course_name,
                "section_number": course.get("section_number", ""),
                "time_text": course.get("time_text", ""),
                "room": course.get("room", ""),
                "credit_hours": course.get("credit_hours", course.get("hours", 3)),
                "doctor_name": doctor_name,
                "section_status": section_status,
                "student_course_status": student_status,
            })

    if not courses:
        return {
            "status": "NO_REGISTERABLE_COURSES",
            "message": "لا توجد مواد متاحة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
            "courses": [],
            "formatted_courses": "",
            "count": 0,
        }

    table_lines = [
        "| # | رمز المادة | اسم المادة | الشعبة | الوقت | القاعة | الساعات | المدرس |",
        "|---|------------|------------|--------|-------|--------|---------|--------|",
    ]

    for idx, c in enumerate(courses, start=1):
        table_lines.append(
            f"| {idx} | {c['course_code']} | {c['course_name_ar']} | "
            f"{c['section_number']} | {c['time_text']} | {c['room']} | "
            f"{c['credit_hours']} | {c['doctor_name']} |"
        )

    return {
        "status": "SUCCESS",
        "message": f"يوجد {len(courses)} مادة مناسبة للتسجيل حاليًا بناءً على خطتك الدراسية والمواد المجتازة عندك.",
        "courses": courses,
        "formatted_courses": "\n".join(table_lines),
        "count": len(courses),
    }


# Force strict final versions to override older functions above.
from tools.strict_schedule_tools import (
    list_available_registerable_courses,
    build_schedule_from_session_jsonl,
)


# Re-force smart fallback strict versions.
from tools.strict_schedule_tools import (
    list_available_registerable_courses,
    build_schedule_from_session_jsonl,
)


# =========================================================
# FINAL OVERRIDE DIRECTLY IN schedule_tools.py
# Priority:
# 1) exact schedule with requested days + requested time + requested hours
# 2) best schedule with requested days + requested time
# 3) best schedule with requested days only, relaxing time
# =========================================================

from itertools import combinations as _final_combinations

from tools.strict_schedule_tools import (
    _file as _final_file,
    _current_schedule_file as _final_current_schedule_file,
    _load_jsonl as _final_load_jsonl,
    _save_jsonl as _final_save_jsonl,
    _is_registerable as _final_is_registerable,
    _prepare as _final_prepare,
    _normalize_days as _final_normalize_days,
    _matches_days as _final_matches_days,
    _matches_time as _final_matches_time,
    _combo_conflict as _final_combo_conflict,
    _hours as _final_hours,
    _schedule_table as _final_schedule_table,
)


def _final_valid_combos(candidates, max_credit_hours, max_courses=None):
    valid = []

    for r in range(1, len(candidates) + 1):
        if max_courses is not None and r > int(max_courses):
            continue

        for combo in _final_combinations(candidates, r):
            combo = list(combo)
            total = sum(_final_hours(c) for c in combo)

            if total > max_credit_hours:
                continue

            if _final_combo_conflict(combo):
                continue

            valid.append(combo)

    return valid


def _final_pick_best(combos, desired_credit_hours=None):
    if not combos:
        return None

    if desired_credit_hours is not None:
        desired_credit_hours = int(desired_credit_hours)

        return max(
            combos,
            key=lambda combo: (
                sum(_final_hours(c) for c in combo),
                -abs(desired_credit_hours - sum(_final_hours(c) for c in combo)),
                -len(combo),
            ),
        )

    return max(
        combos,
        key=lambda combo: (
            sum(_final_hours(c) for c in combo),
            -len(combo),
        ),
    )


def _final_filter_courses(raw_courses, preferred_days=None, start_time=None, end_time=None):
    courses = []

    for raw in raw_courses:
        if not _final_is_registerable(raw):
            continue

        course = _final_prepare(raw)

        if preferred_days and not _final_matches_days(course, preferred_days):
            continue

        if start_time and end_time and not _final_matches_time(course, start_time, end_time):
            continue

        courses.append(course)

    return courses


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
    path = _final_file(session_id)

    if not path.exists():
        return {
            "status": "NO_COURSES_FILE",
            "message": "قبل بناء الجدول لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية.",
            "schedule": [],
            "formatted_schedule": "",
            "total_credit_hours": 0,
        }

    preferred_days = _final_normalize_days(preferred_days)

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

    raw_courses = _final_load_jsonl(path)

    # 1) Strict: same days + same time
    strict_candidates = _final_filter_courses(
        raw_courses,
        preferred_days=preferred_days,
        start_time=preferred_start_time,
        end_time=preferred_end_time,
    )

    strict_combos = _final_valid_combos(
        strict_candidates,
        max_credit_hours=max_credit_hours,
        max_courses=max_courses,
    )

    exact_strict = []
    if desired_credit_hours is not None:
        exact_strict = [
            combo for combo in strict_combos
            if sum(_final_hours(c) for c in combo) == int(desired_credit_hours)
        ]

    if exact_strict:
        selected = _final_pick_best(exact_strict, desired_credit_hours)
        status = "SUCCESS"
        note = "تم الالتزام بالأيام والوقت وعدد الساعات المطلوبة."

    else:
        strict_best = _final_pick_best(strict_combos, desired_credit_hours)

        # إذا أفضل جدول ضمن الوقت أقل من 6 ساعات، جرّب نحافظ على الأيام ونخفف الوقت
        use_relaxed_time = True

        if strict_best:
            strict_hours = sum(_final_hours(c) for c in strict_best)
            if strict_hours >= min_hours:
                use_relaxed_time = False

        if not use_relaxed_time:
            selected = strict_best
            status = "BEST_POSSIBLE"
            total = sum(_final_hours(c) for c in selected)

            note = (
                f"لم أجد جدولًا مطابقًا تمامًا لـ {desired_credit_hours} ساعات، "
                f"لكن هذا أنسب جدول ممكن ضمن نفس الأيام والوقت المطلوبين، بمجموع {total} ساعات."
                if desired_credit_hours else
                "هذا أنسب جدول ممكن ضمن نفس الأيام والوقت المطلوبين."
            )

        else:
            # 2) Relax time: keep requested days only
            day_candidates = _final_filter_courses(
                raw_courses,
                preferred_days=preferred_days,
                start_time=None,
                end_time=None,
            )

            day_combos = _final_valid_combos(
                day_candidates,
                max_credit_hours=max_credit_hours,
                max_courses=max_courses,
            )

            day_best = _final_pick_best(day_combos, desired_credit_hours)

            if day_best:
                selected = day_best
                status = "BEST_POSSIBLE_RELAXED_TIME"
                total = sum(_final_hours(c) for c in selected)

                note = (
                    f"لم أجد جدولًا يحقق {desired_credit_hours} ساعات مع الالتزام الكامل بالوقت المطلوب، "
                    f"لكن حافظت على الأيام التي طلبتها واخترت أنسب جدول ممكن بمجموع {total} ساعات. "
                    "للوصول لجدول أفضل، جرّب توسيع الوقت أو إضافة أيام أخرى."
                    if desired_credit_hours else
                    "حافظت على الأيام التي طلبتها، لكن خففت شرط الوقت لاختيار أنسب جدول ممكن."
                )

            elif strict_best:
                selected = strict_best
                status = "BEST_POSSIBLE_BELOW_MIN"
                total = sum(_final_hours(c) for c in selected)

                note = (
                    f"لم أجد جدولًا يصل للحد الأدنى 6 ساعات، لكن هذا أقرب جدول ممكن ضمن القيود بمجموع {total} ساعات. "
                    "جرّب توسيع الأيام أو الوقت."
                )

            else:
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
                        "حتى بعد محاولة تخفيف شرط الوقت، لا يوجد جدول مناسب ضمن المواد المتاحة للتسجيل. "
                        "جرّب إضافة أيام أخرى."
                    ),
                    "schedule": [],
                    "formatted_schedule": "",
                    "total_credit_hours": 0,
                }

    total = sum(_final_hours(c) for c in selected)

    _final_save_jsonl(_final_current_schedule_file(session_id), selected)

    constraints = []

    if preferred_days:
        constraints.append(f"الأيام المطلوبة: {', '.join(preferred_days)}")

    if preferred_start_time and preferred_end_time:
        if status == "BEST_POSSIBLE_RELAXED_TIME":
            constraints.append(f"الوقت المطلوب الأصلي: من {preferred_start_time} إلى {preferred_end_time}")
        else:
            constraints.append(f"الوقت المطلوب: من {preferred_start_time} إلى {preferred_end_time}")

    constraints_text = ""
    if constraints:
        constraints_text = "\nالقيود: " + "، ".join(constraints)

    if status == "SUCCESS":
        message = (
            f"تم بناء جدول مطابق للفصل الصيفي يحتوي على {len(selected)} مواد "
            f"بمجموع {total} ساعات معتمدة."
        )
    else:
        message = (
            f"هذا أنسب جدول ممكن للفصل الصيفي، يحتوي على {len(selected)} مواد "
            f"بمجموع {total} ساعات معتمدة."
        )

    return {
        "status": status,
        "message": message + constraints_text + "\n" + note,
        "schedule": selected,
        "courses": selected,
        "formatted_schedule": _final_schedule_table(selected),
        "total_credit_hours": total,
        "semester": "الصيفي",
        "min_credit_hours": min_hours,
        "max_credit_hours": summer_max,
    }


# =========================================================
# FINAL DAY NORMALIZATION FIX
# Overrides the imported _final_normalize_days used by the final schedule builder.
# =========================================================

def _final_normalize_days(days):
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
# FINAL ALLOWED DAYS LOGIC FIX
# The requested days are allowed days, not mandatory days.
# =========================================================

def _final_matches_days(course, preferred_days):
    if not preferred_days:
        return True

    allowed_days = set(preferred_days)

    for meeting in course.get("meetings", []):
        meeting_days = meeting.get("days", [])

        for day in meeting_days:
            if day not in allowed_days:
                return False

    return True
