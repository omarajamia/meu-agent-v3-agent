"""
Session file store for MEU Agent.

Stores and reads session data from runtime_sessions/<session_id>/ only.
No database.
JSONL is used for course lists.
JSON is used for status and current schedule.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


BASE_DIR = Path("runtime_sessions")


def _safe_session_id(session_id: str | None) -> str:
    session_id = (session_id or "demo").strip()
    if not session_id:
        return "demo"

    # Prevent path traversal.
    session_id = session_id.replace("/", "_").replace("\\", "_").replace("..", "_")
    return session_id


def get_session_dir(session_id: str | None) -> Path:
    sid = _safe_session_id(session_id)
    path = BASE_DIR / sid
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    rows: list[dict[str, Any]] = []

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    rows.append(value)
            except json.JSONDecodeError:
                continue

    return rows


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default

    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def load_available_courses(session_id: str | None = "demo") -> list[dict[str, Any]]:
    """
    Load courses fetched by scraper/demo from:
    runtime_sessions/<session_id>/available_courses.jsonl
    """
    path = get_session_dir(session_id) / "available_courses.jsonl"
    return _read_jsonl(path)


def save_available_courses(session_id: str | None, courses: list[dict[str, Any]]) -> None:
    """
    Save scraper/demo courses to:
    runtime_sessions/<session_id>/available_courses.jsonl
    """
    path = get_session_dir(session_id) / "available_courses.jsonl"
    _write_jsonl(path, courses)


def load_current_schedule(session_id: str | None = "demo") -> list[dict[str, Any]]:
    """
    Load current schedule.

    Supports both:
    - current_schedule.json
    - current_schedule.jsonl
    """
    session_dir = get_session_dir(session_id)

    json_path = session_dir / "current_schedule.json"
    jsonl_path = session_dir / "current_schedule.jsonl"

    if json_path.exists():
        data = _read_json(json_path, [])
        return data if isinstance(data, list) else []

    if jsonl_path.exists():
        return _read_jsonl(jsonl_path)

    return []


def save_current_schedule(session_id: str | None, schedule: list[dict[str, Any]]) -> None:
    """
    Save current schedule to:
    runtime_sessions/<session_id>/current_schedule.json
    """
    path = get_session_dir(session_id) / "current_schedule.json"
    _write_json(path, schedule)


def load_portal_status(session_id: str | None = "demo") -> dict[str, Any]:
    """
    Load scraper/portal status from:
    runtime_sessions/<session_id>/portal_status.json
    """
    path = get_session_dir(session_id) / "portal_status.json"
    data = _read_json(path, {})

    if isinstance(data, dict):
        return data

    return {}


def save_portal_status(session_id: str | None, status: dict[str, Any]) -> None:
    path = get_session_dir(session_id) / "portal_status.json"
    _write_json(path, status)


def delete_session_files(session_id: str | None) -> None:
    """
    Delete files for a specific session.
    Does not delete the demo session unless explicitly passed.
    """
    session_dir = get_session_dir(session_id)

    for filename in [
        "available_courses.jsonl",
        "portal_status.json",
        "current_schedule.json",
        "current_schedule.jsonl",
    ]:
        path = session_dir / filename
        if path.exists():
            path.unlink()
import json
import shutil
from pathlib import Path
from datetime import datetime, timedelta


RUNTIME_SESSIONS_DIR = Path("runtime_sessions")


def _session_dir(session_id: str) -> Path:
    path = RUNTIME_SESSIONS_DIR / str(session_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def save_portal_result_to_jsonl(session_id: str, result: dict, ttl_minutes: int = 180) -> dict:
    """
    Save portal scraping result into runtime_sessions/<session_id>.

    Files:
    - portal_status.json
    - available_courses.jsonl
    """
    session_dir = _session_dir(session_id)

    status = result.get("status", "UNKNOWN")
    message = result.get("message", "")
    courses = result.get("courses", []) or []

    now = datetime.utcnow()
    expires_at = now + timedelta(minutes=ttl_minutes)

    portal_status = {
        "status": status,
        "message": message,
        "courses_count": len(courses),
        "saved_at": now.isoformat() + "Z",
        "expires_at": expires_at.isoformat() + "Z",
    }

    save_json(session_dir / "portal_status.json", portal_status)
    save_jsonl(session_dir / "available_courses.jsonl", courses)

    return {
        **result,
        "courses_count": len(courses),
        "session_id": session_id,
    }


def get_live_courses_payload(session_id: str) -> dict:
    path = _session_dir(session_id) / "available_courses.jsonl"

    if not path.exists():
        return {
            "found": False,
            "courses_count": 0,
            "courses": [],
            "message": "لا يوجد ملف مواد متاحة لهذه الجلسة.",
        }

    courses = []

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            try:
                courses.append(json.loads(line))
            except json.JSONDecodeError:
                pass

    return {
        "found": True,
        "courses_count": len(courses),
        "courses": courses,
        "message": "تم تحميل المواد المتاحة من ملف الجلسة.",
    }


def load_portal_status(session_id: str) -> dict:
    path = _session_dir(session_id) / "portal_status.json"

    if not path.exists():
        return {
            "status": "NO_STATUS",
            "message": "لم يتم تحديث المواد بعد.",
            "courses_count": 0,
        }

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "status": "STATUS_READ_ERROR",
            "message": "تعذر قراءة حالة البوابة.",
            "courses_count": 0,
        }


def load_current_schedule(session_id: str) -> dict:
    path = _session_dir(session_id) / "current_schedule.json"

    if not path.exists():
        return {
            "found": False,
            "courses": [],
            "message": "لا يوجد جدول محفوظ حاليًا.",
        }

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "found": True,
            **data,
        }
    except Exception:
        return {
            "found": False,
            "courses": [],
            "message": "تعذر قراءة الجدول الحالي.",
        }


def save_current_schedule(session_id: str, schedule: dict) -> dict:
    path = _session_dir(session_id) / "current_schedule.json"
    save_json(path, schedule)
    return schedule


def delete_session_files(session_id: str) -> None:
    session_dir = RUNTIME_SESSIONS_DIR / str(session_id)

    if session_dir.exists():
        shutil.rmtree(session_dir)