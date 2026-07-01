"""
Schedule Tools — build and modify student schedules from session JSONL only.
No database. No prerequisites check by the tool.
The scraper/session JSONL is the single source of truth.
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
    return str(course.get("course_name") or course.get("course_name_ar") or course.get("name") or "").strip()


def _get_section(course: dict) -> str:
    return str(course.get("section") or course.get("section_number") or "").strip()


def _get_time(course: dict) -> str:
    return str(course.get("time") or course.get("time_text") or "").strip()


def _get_room(course: dict) -> str:
    return str(course.get("room") or "").strip()


def _get_status(course: dict) -> str:
    return str(course.get("status") or "").strip()


def _get_reason(course: dict) -> str:
    return str(course.get("reason") or "").strip()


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


def _is_registerable(course: dict) -> bool:
    """
    A course is registerable only if scraper says it is registerable
    OR its status clearly means available.
    """
    if "is_registerable" in course:
        return bool(course.get("is_registerable"))

    status = _get_status(course).lower()

    blocked_words = [
        "غير متاحة",
        "غير متاح",
        "مغلقة",
        "مغلق",
        "ممتلئة",
        "ممتلئ",
        "closed",
        "full",
        "unavailable",
    ]

    if any(word in status for word in blocked_words):
        return False

    allowed_words = [
        "متاحة",
        "متاح",
        "مفتوحة",
        "مفتوح",
        "available",
        "open",
    ]

    if any(word in status for word in allowed_words):
        return True

    return False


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
        _get_reason(course),
        _get_prerequisite(course),
        str(course.get("doctor_name") or ""),
        str(course.get("notes") or ""),
    ]

    return any(kw in str(v).lower() for v in fields)


def _parse_days(time_text: str) -> list[str]:
    """
    Example:
    ث خ 10:00-11:30 -> ["ث", "خ"]
    ح ن 08:00-09:30 -> ["ح", "ن"]
    """
    text = (time_text or "").strip()
    if not text:
        return []

    days: list[str] = []

    for part in text.split():
        if ":" in part or "-" in part:
            break

        day = _normalize_day(part)
        if day in DAY_NAMES and day not in days:
            days.append(day)

    return days


def _parse_time_range(time_text: str) -> tuple[int | None, int | None]:
    """
    Example:
    ث خ 10:00-11:30 -> (600, 690)
    """
    text = (time_text or "").strip()
    match = re.search(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", text)

    if not match:
        return None, None

    sh, sm, eh, em = match.groups()
    start = int(sh) * 60 + int(sm)
    end = int(eh) * 60 + int(em)

    return start, end


def _overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return max(a_start, b_start) < min(a_end, b_end)


def _has_time_conflict(schedule: list[dict], candidate: dict) -> bool:
    cand_days = set(_parse_days(_get_time(candidate)))
    cand_start, cand_end = _parse_time_range(_get_time(candidate))

    if not cand_days or cand_start is None or cand_end is None:
        return False

    for existing in schedule:
        ex_days = set(_parse_days(_get_time(existing)))
        ex_start, ex_end = _parse_time_range(_get_time(existing))

        if not ex_days or ex_start is None or ex_end is None:
            continue

        if cand_days & ex_days and _overlap(cand_start, cand_end, ex_start, ex_end):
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
    status = _get_status(course)
    reason = _get_reason(course)
    prereq = _get_prerequisite(course)

    line = (
        f"{prefix}{code} - {name}\n"
        f"   الشعبة: {section} | الوقت: {time} | القاعة: {room} | الحالة: {status}"
    )

    if prereq:
        line += f"\n   المتطلب السابق: {prereq}"

    if reason:
        line += f"\n   السبب/الملاحظة: {reason}"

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


def build_schedule_from_session_jsonl(
    session_id: str,
    preferred_days: list[str] | None = None,
    wanted_courses: list[str] | None = None,
    excluded_courses: list[str] | None = None,
    max_courses: int = 5,
) -> dict[str, Any]:
    courses = load_available_courses(session_id)

    if not courses:
        return {
            "status": "NO_COURSES",
            "message": "لا توجد مواد في ملف الجلسة. اضغط زر جلب المواد المتاحة أولاً أو استخدم demo mode.",
            "schedule": [],
        }

    preferred_days = [_normalize_day(d) for d in (preferred_days or [])]
    wanted_courses = [(x or "").strip().lower() for x in (wanted_courses or []) if (x or "").strip()]
    excluded_courses = [(x or "").strip().lower() for x in (excluded_courses or []) if (x or "").strip()]

    registerable_courses = [c for c in courses if _is_registerable(c)]
    unavailable_courses = [c for c in courses if not _is_registerable(c)]

    pool = []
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

    for course in pool:
        if len(schedule) >= max_courses:
            break

        code = _get_code(course)

        if code and code in used_codes:
            continue

        if _has_time_conflict(schedule, course):
            continue

        schedule.append(course)

        if code:
            used_codes.add(code)

    if not schedule:
        return {
            "status": "NO_MATCH",
            "message": "لم أجد جدول مناسب من المواد القابلة للتسجيل حسب الشروط المطلوبة.",
            "schedule": [],
            "unavailable_count": len(unavailable_courses),
        }

    save_current_schedule(session_id, schedule)

    return {
        "status": "OK",
        "message": f"تم بناء جدول يحتوي على {len(schedule)} مادة من المواد القابلة للتسجيل فقط.",
        "schedule": schedule,
        "courses_count": len(schedule),
        "unavailable_courses_count": len(unavailable_courses),
        "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(schedule, start=1)),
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
            "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(schedule, start=1)),
        }

    new_schedule = [c for c in schedule if c is not to_remove]
    save_current_schedule(session_id, new_schedule)

    return {
        "status": "OK",
        "message": f"تم حذف {_get_code(to_remove)} - {_get_name(to_remove)} من جدولك.",
        "removed": to_remove,
        "schedule": new_schedule,
        "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(new_schedule, start=1)),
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
            "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(schedule, start=1)),
        }

    new_schedule = [c for c in schedule if c is not to_remove]
    available_courses = load_available_courses(session_id)

    current_codes = {_get_code(c) for c in new_schedule}
    preferred_kws = [
        (x or "").strip().lower()
        for x in (preferred_replacement_keywords or [])
        if (x or "").strip()
    ]

    candidates = []

    for course in available_courses:
        code = _get_code(course)

        if not _is_registerable(course):
            continue

        if code and code in current_codes:
            continue

        if has_same_code := (code and code == _get_code(to_remove)):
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
            "message": f"تم حذف {_get_name(to_remove)}، لكن لم أجد بديل مناسب من المواد القابلة للتسجيل بدون تعارض.",
            "removed": to_remove,
            "schedule": new_schedule,
            "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(new_schedule, start=1)),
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
        "formatted_schedule": "\n\n".join(_format_course(c, i) for i, c in enumerate(new_schedule, start=1)),
    }
