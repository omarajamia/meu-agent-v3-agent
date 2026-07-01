from __future__ import annotations

from tools.session_file_store import (
    load_available_courses,
    load_portal_status,
)


def get_live_courses_payload(session_id: str) -> dict:
    """
    Return courses fetched by the scraper for this session.
    This tool does not scrape by itself; the UI/scraper should create the JSONL first.
    """
    courses = load_available_courses(session_id)
    portal_status = load_portal_status(session_id)

    if not courses:
        return {
            "status": "NO_COURSES",
            "message": "لا توجد مواد محفوظة لهذه الجلسة. اضغط زر جلب المواد المتاحة أو استخدم demo mode.",
            "courses": [],
            "portal_status": portal_status,
        }

    registerable = []
    unavailable = []

    for course in courses:
        is_registerable = course.get("is_registerable")
        status = str(course.get("status") or "")

        if is_registerable is True or "متاحة" in status or "مفتوحة" in status:
            if "غير متاحة" not in status and "مغلقة" not in status and "ممتلئة" not in status:
                registerable.append(course)
            else:
                unavailable.append(course)
        else:
            unavailable.append(course)

    return {
        "status": "OK",
        "message": f"تم العثور على {len(courses)} مادة/شعبة في بيانات الجلسة.",
        "total_count": len(courses),
        "registerable_count": len(registerable),
        "unavailable_count": len(unavailable),
        "courses": courses,
        "registerable_courses": registerable,
        "unavailable_courses": unavailable,
        "portal_status": portal_status,
    }
