from datetime import datetime, timedelta


_SESSION_DATA: dict[str, dict] = {}


def save_portal_result(session_id: str, portal_result: dict, ttl_minutes: int = 30) -> None:
    """
    Save portal result temporarily in RAM only.
    No database. No files. No password storage.
    """
    _SESSION_DATA[session_id] = {
        "portal_result": portal_result,
        "expires_at": datetime.now() + timedelta(minutes=ttl_minutes),
    }


def get_portal_result(session_id: str) -> dict:
    """
    Get portal result for this chat session.
    """
    item = _SESSION_DATA.get(session_id)

    if not item:
        return {
            "status": "NO_SESSION_DATA",
            "message": "لا توجد بيانات محفوظة لهذه الجلسة. اضغط زر جلب المواد أولًا.",
            "courses": [],
        }

    if datetime.now() > item["expires_at"]:
        delete_session_data(session_id)
        return {
            "status": "SESSION_EXPIRED",
            "message": "انتهت صلاحية بيانات الجلسة. أعد جلب المواد من صفحة الطالب.",
            "courses": [],
        }

    return item["portal_result"]


def delete_session_data(session_id: str) -> None:
    """
    Delete all temporary data for the student session.
    """
    _SESSION_DATA.pop(session_id, None)


def cleanup_expired_sessions() -> None:
    """
    Delete expired sessions from RAM.
    """
    now = datetime.now()
    expired = [
        session_id
        for session_id, item in _SESSION_DATA.items()
        if now > item["expires_at"]
    ]

    for session_id in expired:
        delete_session_data(session_id)
