import json
import re
import uuid
from html import escape
from textwrap import dedent
from typing import Any, Dict, List, Optional

import requests
import streamlit as st
from dotenv import load_dotenv

from pathlib import Path
import shutil
from tools.schedule_tools import list_available_registerable_courses
from tools.session_file_store import (
    delete_session_files,
    get_live_courses_payload,
    load_portal_status,
)


# =========================================================
# Basic setup
# =========================================================

load_dotenv(".env")

st.set_page_config(
    page_title="MEU IT Intelligent Assistant",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded",
)


# =========================================================
# Small helpers
# =========================================================

def html(block: str) -> None:
    st.markdown(dedent(block).strip(), unsafe_allow_html=True)


def ensure_session_id() -> None:
    if "session_id" not in st.session_state:
        try:
            sid = st.query_params.get("sid")
            if sid:
                st.session_state.session_id = sid
            else:
                new_sid = str(uuid.uuid4())
                st.session_state.session_id = new_sid
                st.query_params["sid"] = new_sid
        except Exception:
            st.session_state.session_id = str(uuid.uuid4())


def get_text(value: Any) -> str:
    """Extract readable text from several possible agent/API response shapes."""
    if value is None:
        return ""

    if isinstance(value, str):
        return value.strip()

    if isinstance(value, dict):
        for key in ("answer", "response", "content", "message", "text", "result", "output"):
            if key in value:
                text = get_text(value.get(key))
                if text:
                    return text

        # Google ADK event shape: {"content": {"parts": [{"text": "..."}]}}
        content = value.get("content")
        if isinstance(content, dict):
            parts = content.get("parts") or []
            texts = []
            for part in parts:
                if isinstance(part, dict) and part.get("text"):
                    texts.append(str(part["text"]))
            if texts:
                return "\n".join(texts).strip()

        return ""

    if isinstance(value, list):
        texts = [get_text(item) for item in value]
        texts = [item for item in texts if item]
        return "\n".join(texts).strip()

    return str(value).strip()


def extract_sse_text(response_text: str) -> str:
    """Parse ADK /run_sse output and return the last assistant text."""
    collected: List[str] = []

    for raw_line in response_text.splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue

        payload = line.removeprefix("data:").strip()
        if not payload or payload == "[DONE]":
            continue

        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            continue

        text = get_text(event)
        if text:
            collected.append(text)

    return collected[-1].strip() if collected else ""


def normalize_api_url(url: str) -> str:
    return (url or "").strip().rstrip("/")


def contains_sensitive_login_data(text: str) -> bool:
    """Block passwords/API keys from being sent to the agent or stored in chat history."""
    text = (text or "").lower()

    sensitive_words = [
        "password",
        "pass:",
        "pass =",
        "pass=",
        "كلمة المرور",
        "كلمه المرور",
        "باسورد",
        "الباسورد",
        "كود الدخول",
        "api_key",
        "google_api_key",
        "gemini_api_key",
    ]

    return any(word in text for word in sensitive_words)


def load_mock_available_courses(session_id: str) -> dict:
    """
    Loads the simulated summer available courses file into the active session.
    This replaces scraping the real MEU portal.

    Source:
    available_courses_32_hours_FIXED.jsonl

    Target:
    runtime_sessions/<session_id>/available_courses.jsonl
    """

    base_dir = Path(__file__).resolve().parent
    source_file = base_dir / "available_courses_32_hours_FIXED.jsonl"

    if not source_file.exists():
        source_file = Path.home() / "available_courses_32_hours_FIXED.jsonl"

    if not source_file.exists():
        return {
            "status": "ERROR",
            "message": "ملف المواد المحاكية غير موجود: available_courses_32_hours_FIXED.jsonl",
            "courses_count": 0,
            "registerable_courses_count": 0,
        }

    session_dir = base_dir / "runtime_sessions" / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    target_file = session_dir / "available_courses.jsonl"
    shutil.copyfile(source_file, target_file)

    courses_count = 0
    registerable_courses_count = 0

    with target_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            course = json.loads(line)
            courses_count += 1

            if course.get("can_register") is True:
                registerable_courses_count += 1

    portal_status_file = session_dir / "portal_status.json"
    portal_status_file.write_text(
        json.dumps(
            {
                "status": "SUCCESS_AVAILABLE_COURSES",
                "message": "تم تحميل مواد الفصل الصيفي من البوابة المحاكية بنجاح.",
                "source": "MEU Mock Registration Portal",
                "semester": "الصيفي",
                "min_credit_hours": 6,
                "max_credit_hours": 12,
                "courses_count": courses_count,
                "registerable_courses_count": registerable_courses_count,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "status": "SUCCESS_AVAILABLE_COURSES",
        "message": "تم تحميل مواد الفصل الصيفي من البوابة المحاكية بنجاح.",
        "courses_count": courses_count,
        "registerable_courses_count": registerable_courses_count,
        "output_file": str(target_file),
    }


# =========================================================
# Orchestrator bridge
# =========================================================

class OrchestratorError(Exception):
    pass


def build_agent_message(user_message: str, ui_language: str) -> str:
    """
    The UI does not decide the answer.
    It only adds session context and project rules so the orchestrator can route correctly.
    """
    sid = st.session_state.session_id
    courses_refreshed = bool(st.session_state.get("courses_refreshed_this_session", False))

    # Important: an old available_courses.jsonl file may still exist under runtime_sessions/<sid>.
    # Do not treat that stale file as refreshed unless the student clicked the refresh button
    # during the current Streamlit session.
    portal_status = load_portal_status(sid) if courses_refreshed else {}
    live_payload = get_live_courses_payload(sid) if courses_refreshed else {}
    courses_count = live_payload.get("courses_count") or len(live_payload.get("courses", []) or [])
    portal_status_label = portal_status.get("status", "NO_STATUS") if courses_refreshed else "NO_STATUS"

    preferred_language = "Arabic" if ui_language == "ar" else "English"

    return f"""
[UI_CONTEXT]
student_session_id: {sid}
preferred_response_language: {preferred_language}
portal_status: {portal_status_label}
available_courses_count: {courses_count}

Assistant identity:
- You are an intelligent academic assistant specialized for the Faculty of Information Technology at Middle East University (MEU).
- You can help students with:
  1. available registration courses,
  2. schedule building and schedule modification,
  3. replacing or removing courses from a proposed schedule,
  4. doctor / instructor information,
  5. study plans for IT majors,
  6. GPA and academic advice,
  7. general questions about the IT faculty and registration process.
- If the student greets you or asks a general question, answer naturally and explain what you can help with.
- Do NOT tell the student to refresh available courses unless the student's request actually needs live/available course data.

Mandatory refresh rule ONLY for course-registration actions:
- The student MUST refresh/load available courses before:
  1. viewing available courses,
  2. building a schedule,
  3. replacing a course in a schedule,
  4. removing a course from a schedule,
  5. modifying a schedule based on available sections.
- If available_courses_count is 0 and the student asks for one of the actions above, say clearly:
  "قبل ما أقدر أعرض المواد المتاحة أو أبني جدول، لازم تضغط زر تحديث المواد المتاحة من القائمة الجانبية حتى أقرأ المواد المتاحة إلك."
- If available_courses_count is 0, do NOT build a schedule from memory.
- If available_courses_count is 0, do NOT invent available courses.
- If available_courses_count is 0, do NOT ask about major/completed courses as a replacement for refreshing courses.

Schedule rules after courses are loaded:
- Schedules must be built ONLY from the temporary JSONL file for the provided student_session_id.
- Use only courses with can_register=true, section_status="مفتوحة", and student_course_status="متاحة للتسجيل".
- Current semester is summer.
- Summer allowed range is 6 to 12 credit hours.
- If the student says only "بدي جدول" without preferences, ask for preferred days, preferred time window, and desired hours/courses before building.
- Display schedules as clean Markdown tables.

Available courses rules after courses are loaded:
- If the student asks "شو المواد المتاحة؟", "اعرض المواد المتاحة", or similar, show the registerable courses immediately.
- Do not ask "هل تريد رؤية القائمة؟"; show it directly.
- Display available courses as a clean Markdown table.

Instructor rule:
- Never treat "ه ت" as a doctor name.
- "ه ت" means هيئة تدريسية / instructor not announced.
- Display it as: "اسم المدرس غير معلن حاليًا".

Response style:
- If the student writes Arabic, answer in Arabic.
- If the student writes English, answer in English.
- Be helpful, natural, and not overly rigid.
- For a greeting like "مرحبا", introduce yourself as the MEU IT intelligent assistant and mention examples of what the student can ask.

[STUDENT_MESSAGE]
{user_message}
""".strip()



def call_adk_web_orchestrator(agent_message: str) -> str:
    """
    Calls Google ADK web server if it is running.

    Important:
    This version intentionally does NOT read st.secrets.
    In Cloud Shell / local Streamlit, st.secrets raises StreamlitSecretNotFoundError
    when no .streamlit/secrets.toml exists. We only use environment variables.

    Expected server: adk web --host 0.0.0.0 --port 8000
    Optional env vars:
      ADK_WEB_URL=http://127.0.0.1:8000
      ADK_APP_NAME=meu_agent_v3_agent_ready
      ADK_USER_ID=streamlit_student
    """
    import os

    base_url = normalize_api_url(os.getenv("ADK_WEB_URL", "http://127.0.0.1:8000"))
    app_name = os.getenv("ADK_APP_NAME", "meu_agent_v3_agent_ready")
    user_id = os.getenv("ADK_USER_ID", "streamlit_student")
    sid = st.session_state.session_id

    # Create/ensure session. If it already exists, ignore the error.
    session_url = f"{base_url}/apps/{app_name}/users/{user_id}/sessions/{sid}"
    try:
        requests.post(session_url, json={"state": {"student_session_id": sid}}, timeout=8)
    except requests.RequestException:
        pass

    payload = {
        "app_name": app_name,
        "user_id": user_id,
        "session_id": sid,
        "new_message": {
            "role": "user",
            "parts": [{"text": agent_message}],
        },
    }

    # Prefer SSE because ADK commonly supports it.
    try:
        r = requests.post(f"{base_url}/run_sse", json=payload, timeout=120)
        if r.status_code < 400:
            text = extract_sse_text(r.text)
            if text:
                return text
    except requests.RequestException:
        pass

    # Fallback to non-SSE endpoint when available.
    try:
        r = requests.post(f"{base_url}/run", json=payload, timeout=120)
        if r.status_code >= 400:
            raise OrchestratorError(f"ADK server returned {r.status_code}: {r.text[:250]}")
        try:
            data = r.json()
            text = get_text(data)
        except Exception:
            text = r.text.strip()
        if text:
            return text
    except requests.RequestException as exc:
        raise OrchestratorError(f"ADK web server is not reachable at {base_url}. {exc}") from exc

    raise OrchestratorError("The ADK server responded, but no readable assistant answer was returned.")


def call_http_orchestrator(agent_message: str) -> str:
    """
    Optional custom endpoint fallback.
    Set ORCHESTRATOR_URL if you have your own API wrapper.
    Example: ORCHESTRATOR_URL=http://127.0.0.1:9000/chat
    """
    import os

    url = normalize_api_url(os.getenv("ORCHESTRATOR_URL", ""))
    if not url:
        raise OrchestratorError("No custom ORCHESTRATOR_URL configured.")

    payloads = [
        {"message": agent_message, "session_id": st.session_state.session_id},
        {"input": agent_message, "session_id": st.session_state.session_id},
        {"query": agent_message, "session_id": st.session_state.session_id},
    ]

    last_error = ""
    for payload in payloads:
        try:
            r = requests.post(url, json=payload, timeout=120)
            if r.status_code >= 400:
                last_error = f"{r.status_code}: {r.text[:250]}"
                continue
            try:
                data = r.json()
                text = get_text(data)
            except Exception:
                text = r.text.strip()
            if text:
                return text
        except requests.RequestException as exc:
            last_error = str(exc)

    raise OrchestratorError(f"Custom orchestrator did not return a readable answer. {last_error}")




def needs_available_courses_data(user_message: str) -> bool:
    """
    Returns True only for requests that require the loaded available-courses JSONL file.
    General questions, greetings, doctor info, GPA, and study-plan questions do not require refresh.
    """
    msg = (user_message or "").strip().lower()

    schedule_keywords = [
        "جدول",
        "ابنيلي",
        "اعمل جدول",
        "بدي جدول",
        "رتبلي",
        "schedule",
        "timetable",
    ]

    registration_keywords = [
        "بدي انزل مواد",
        "بدي أنزل مواد",
        "انزل مواد",
        "أنزل مواد",
        "تنزيل مواد",
        "نزل مواد",
        "تسجيل مواد",
        "اسجل مواد",
        "أسجل مواد",
        "بدي اسجل",
        "بدي أسجل",
        "اختيار مواد",
        "اختار مواد",
        "أنصحني بمواد",
        "انصحني بمواد",
    ]

    available_courses_keywords = [
        "المواد المتاحة",
        "مواد متاحة",
        "شو المواد",
        "اعرض المواد",
        "المتاح",
        "available courses",
        "courses available",
    ]

    modify_keywords = [
        "بدل",
        "ابدل",
        "تبديل",
        "استبدل",
        "غير",
        "حذف",
        "احذف",
        "شيل",
        "remove",
        "replace",
        "change",
    ]

    return (
        any(k in msg for k in schedule_keywords)
        or any(k in msg for k in registration_keywords)
        or any(k in msg for k in available_courses_keywords)
        or any(k in msg for k in modify_keywords)
    )


def courses_are_loaded_for_current_session() -> bool:
    """
    Courses count alone is not enough because runtime_sessions/<sid>/available_courses.jsonl
    may be left over from an older run. The student must click Refresh in the current
    Streamlit session before course/schedule requests are allowed.
    """
    if not st.session_state.get("courses_refreshed_this_session", False):
        return False

    payload = get_live_courses_payload(st.session_state.session_id)
    count = payload.get("courses_count") or len(payload.get("courses", []) or [])
    return count > 0


def mandatory_refresh_message() -> str:
    if st.session_state.get("ui_lang", "ar") == "en":
        return (
            "Before I can show available courses based on the student's study plan and completed courses, build a schedule, or modify a schedule, "
            "please click **Refresh available courses** from the sidebar first. "
            "After that, I can build the schedule based only on your currently available registration courses."
        )

    return (
        "قبل ما أقدر أعرض المواد المتاحة أو أبني جدول أو أعدّل جدول، "
        "لازم أولًا تضغط زر **تحديث المواد المتاحة** من القائمة الجانبية حتى أقرأ موادك الحالية. "
        "بعد التحديث بقدر أبني الجدول بناءً على المواد المتاحة إلك فقط."
    )




def is_available_courses_request(user_message: str) -> bool:
    msg = (user_message or "").strip().lower()
    keywords = [
        "شو المواد المتاحة",
        "المواد المتاحة",
        "مواد متاحة",
        "اعرض المواد",
        "عرض المواد",
        "المتاح للتسجيل",
        "available courses",
        "show courses",
    ]
    return any(k in msg for k in keywords)


def is_bare_schedule_request(user_message: str) -> bool:
    msg = (user_message or "").strip().lower()
    bare_requests = [
        "بدي جدول",
        "اعمل جدول",
        "ابنيلي جدول",
        "بدي اعمل جدول",
        "بدي أعمل جدول",
        "ابدأ اعمل جدول",
        "ابدا اعمل جدول",
        "بدي انزل مواد",
        "بدي أنزل مواد",
        "انزل مواد",
        "أنزل مواد",
        "بدي اسجل مواد",
        "بدي أسجل مواد",
        "schedule",
        "make schedule",
    ]
    return any(k == msg for k in bare_requests)


def format_available_courses_response(session_id: str) -> str:
    result = list_available_registerable_courses(session_id=session_id)

    if result.get("status") != "SUCCESS":
        return result.get("message") or "لا توجد مواد متاحة للتسجيل حاليًا."

    return (
        f"{result.get('message')}\n\n"
        f"{result.get('formatted_courses')}\n\n"
        "هاي هي المواد التي حالتها **متاحة للتسجيل** فقط. "
        "إذا بدك أبني جدول منها، احكيلي الأيام المفضلة، الوقت المناسب، وكم ساعة بدك تنزل بالصيفي."
    )


def schedule_preferences_question() -> str:
    return (
        "تمام، بقدر أبني جدول بناءً على المواد المتاحة للتسجيل عندك.\n\n"
        "قبل ما أبني الجدول، احكيلي:\n\n"
        "1. شو الأيام المفضلة؟ مثل: الأحد والثلاثاء والخميس.\n"
        "2. شو الوقت المناسب إلك؟ مثل: من 9 إلى 1.\n"
        "3. كم ساعة بدك تنزل بالصيفي؟ الحد المسموح بالصيفي من 6 إلى 12 ساعة."
    )




# =========================================================
# Study plan direct handling
# =========================================================

def _clean_ar_text(value: str) -> str:
    text = (value or "").strip().lower()
    text = text.replace("ـ", "")
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي")
    text = re.sub(r"\s+", " ", text)
    return text


def is_study_plan_request(user_message: str) -> bool:
    """Detect study-plan questions. These do NOT require refreshing available courses."""
    msg = _clean_ar_text(user_message)

    plan_words = [
        "خطة", "خطه", "الخطة", "الخطه", "الخطة الدراسية", "الخطه الدراسيه",
        "study plan", "plan",
    ]

    # Avoid treating normal schedule/course-registration requests as study-plan requests.
    schedule_only_words = [
        "ابني جدول", "اعمل جدول", "بدي جدول", "جدول", "انزل مواد", "تسجيل مواد",
    ]

    if any(k in msg for k in schedule_only_words) and not any(k in msg for k in ["الخطة", "الخطه", "study plan"]):
        return False

    return any(k in msg for k in plan_words)


def is_study_plan_confirmation(user_message: str) -> bool:
    """Handle follow-up answers like 'نعم' after the assistant asks if the user means the AI study plan."""
    msg = _clean_ar_text(user_message)
    yes_words = {"نعم", "اه", "اها", "ايوه", "اي", "yes", "y", "تمام"}

    if msg not in yes_words:
        return False

    recent_messages = st.session_state.get("messages", [])[-6:]
    for m in recent_messages:
        if m.get("role") != "assistant":
            continue
        content = _clean_ar_text(m.get("content", ""))
        if "هل تقصد" in content and ("خط" in content) and ("ذكاء" in content or "ai" in content):
            return True

    return False


def detect_study_plan_program(user_message: str) -> str:
    msg = _clean_ar_text(user_message)

    if any(k in msg for k in ["ذكاء", "الذكء", "ذكاء صناعي", "ذكاء اصطناعي", "ai", "artificial intelligence", "data science", "علم البيانات"]):
        return "علم البيانات والذكاء الاصطناعي"

    if any(k in msg for k in ["امن سيبراني", "الامن السيبراني", "سايبر", "cyber"]):
        return "الأمن السيبراني"

    if any(k in msg for k in ["هندسة البرمجيات", "هندسه البرمجيات", "software"]):
        return "هندسة البرمجيات"

    if any(k in msg for k in ["نظم المعلومات", "cis", "information systems"]):
        return "نظم المعلومات الحاسوبية"

    if any(k in msg for k in ["علم الحاسوب", "computer science", "cs"]):
        return "علم الحاسوب"

    return ""


def _safe_tool_call(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except TypeError:
        return None


def _extract_course_rows(obj):
    """Extract a list of course dictionaries from several possible tool response shapes."""
    if obj is None:
        return []

    if isinstance(obj, list):
        if all(isinstance(x, dict) for x in obj):
            return obj
        rows = []
        for item in obj:
            rows.extend(_extract_course_rows(item))
        return rows

    if isinstance(obj, dict):
        for key in [
            "courses", "items", "rows", "data", "results", "study_plan", "plan", "records",
            "study_plan_courses", "program_courses",
        ]:
            if key in obj:
                rows = _extract_course_rows(obj.get(key))
                if rows:
                    return rows

        # Sometimes the dict itself is a single course row.
        if any(k in obj for k in ["course_code", "course_name_ar", "course_name_en", "credit_hours"]):
            return [obj]

    return []


def _cell(value) -> str:
    value = "" if value is None else str(value)
    value = value.replace("\n", " ").replace("|", "-").strip()
    return value if value else "-"


def _course_sort_key(row: dict):
    year = row.get("recommended_year") or row.get("year") or row.get("course_level") or ""
    semester = row.get("recommended_semester") or row.get("semester") or ""
    code = row.get("course_code") or row.get("code") or ""
    return (str(year), str(semester), str(code))


def _format_study_plan_rows(program_name: str, rows: list[dict]) -> str:
    rows = sorted(rows, key=_course_sort_key)

    lines = [
        f"أكيد، هاي الخطة الدراسية الكاملة لتخصص **{program_name}**:",
        "",
        "| # | السنة/المستوى | الفصل | رمز المادة | اسم المادة | الساعات | نوع المتطلب | المتطلب السابق |",
        "|---:|---|---|---|---|---:|---|---|",
    ]

    total_hours = 0

    for i, row in enumerate(rows, start=1):
        code = row.get("course_code") or row.get("code") or "-"
        name = row.get("course_name_ar") or row.get("course_name") or row.get("name_ar") or row.get("course_name_en") or row.get("name") or "-"
        hours = row.get("credit_hours") or row.get("hours") or row.get("credit") or ""
        req = (
            row.get("requirement_group_ar")
            or row.get("requirement_type_ar")
            or row.get("requirement_group")
            or row.get("requirement_type")
            or "-"
        )
        prereq = (
            row.get("prerequisite_text_ar")
            or row.get("prerequisite_text")
            or row.get("prerequisite")
            or row.get("prerequisite_codes")
            or "-"
        )
        year = row.get("recommended_year") or row.get("course_level") or row.get("year") or "-"
        semester = row.get("recommended_semester") or row.get("semester") or "-"

        try:
            total_hours += int(hours)
        except Exception:
            pass

        lines.append(
            f"| {i} | {_cell(year)} | {_cell(semester)} | {_cell(code)} | {_cell(name)} | {_cell(hours)} | {_cell(req)} | {_cell(prereq)} |"
        )

    lines.append("")
    if total_hours:
        lines.append(f"**مجموع الساعات الظاهر في الخطة:** {total_hours} ساعة معتمدة.")
    lines.append("ملاحظة: هذه خطة التخصص الدراسية، وليست المواد المتاحة للتسجيل حاليًا. المواد المتاحة للتسجيل تحتاج زر تحديث المواد المتاحة.")

    return "\n".join(lines)


def _format_programs_list(result) -> str:
    programs = _extract_course_rows(result)

    # list_it_programs may return a list of strings instead of dicts.
    if isinstance(result, list) and result and all(not isinstance(x, dict) for x in result):
        names = [str(x).strip() for x in result if str(x).strip()]
    else:
        names = []
        for row in programs:
            name = row.get("program_name_ar") or row.get("program_name") or row.get("name_ar") or row.get("name")
            if name and str(name).strip() not in names:
                names.append(str(name).strip())

    if not names:
        return "احكيلي اسم التخصص المطلوب، مثل: علم البيانات والذكاء الاصطناعي، الأمن السيبراني، هندسة البرمجيات، علم الحاسوب."

    lines = ["أي خطة تخصص بدك؟ التخصصات المتاحة عندي:", ""]
    for name in names:
        lines.append(f"- {name}")
    return "\n".join(lines)


def format_study_plan_response(user_message: str) -> str:
    """Answer study-plan questions directly from tools.study_plan_tools instead of routing to ADK."""
    try:
        from tools.study_plan_tools import list_it_programs, find_study_plan_courses
    except Exception as exc:
        return (
            "أداة الخطط الدراسية غير مربوطة حاليًا داخل المشروع. "
            "تأكد أن الملف `tools/study_plan_tools.py` موجود وفيه `list_it_programs` و `find_study_plan_courses`.\n\n"
            f"تفاصيل الخطأ: `{type(exc).__name__}: {exc}`"
        )

    program_name = detect_study_plan_program(user_message)

    if is_study_plan_confirmation(user_message):
        program_name = "علم البيانات والذكاء الاصطناعي"

    if not program_name:
        programs = list_it_programs()
        return _format_programs_list(programs)

    attempts = [
        lambda: find_study_plan_courses(program_name),
        lambda: find_study_plan_courses(program_name=program_name),
        lambda: find_study_plan_courses(program=program_name),
        lambda: find_study_plan_courses(query=program_name),
        lambda: find_study_plan_courses(major=program_name),
    ]

    result = None
    last_error = None

    for attempt in attempts:
        try:
            result = attempt()
            if result is not None:
                break
        except TypeError as exc:
            last_error = exc
            continue
        except Exception as exc:
            last_error = exc
            break

    if result is None:
        return (
            f"حاولت أجيب خطة **{program_name}** لكن طريقة استدعاء أداة الخطط لا تطابق الكود الحالي.\n"
            "افحص توقيع الدالة بهذا الأمر:\n\n"
            "```bash\npython - <<'PY'\nfrom tools.study_plan_tools import find_study_plan_courses\nimport inspect\nprint(inspect.signature(find_study_plan_courses))\nPY\n```\n"
            f"آخر خطأ: `{type(last_error).__name__}: {last_error}`"
        )

    # If the tool already returns formatted Markdown/text, use it.
    if isinstance(result, str):
        return result

    if isinstance(result, dict):
        for key in ["formatted_plan", "formatted_courses", "formatted_result", "markdown", "answer"]:
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()

    rows = _extract_course_rows(result)
    if rows:
        return _format_study_plan_rows(program_name, rows)

    text = get_text(result)
    if text:
        return text

    return f"ما قدرت أقرأ خطة **{program_name}** من أداة الخطط. تأكد أن الأداة ترجع قائمة مواد أو نص منسق."



# =========================================================
# University / faculty info direct handling
# =========================================================

def _university_data_dir() -> Path:
    return Path(__file__).resolve().parent / "data"


def _flatten_for_search(value: Any) -> str:
    if value is None:
        return ""

    if isinstance(value, str):
        return value

    if isinstance(value, (int, float, bool)):
        return str(value)

    if isinstance(value, list):
        return " ".join(_flatten_for_search(item) for item in value)

    if isinstance(value, dict):
        return " ".join(_flatten_for_search(v) for v in value.values())

    return str(value)


def _load_local_info_rows() -> List[Dict[str, Any]]:
    """
    Load local university/faculty/FAQ rows from data/*.json and data/*.jsonl.

    This is intentionally local-only so the app does not invent university
    contact/info answers or tell the student to check the website when the
    information already exists in project files.
    """
    rows: List[Dict[str, Any]] = []
    data_dir = _university_data_dir()

    if not data_dir.exists():
        return rows

    paths = list(data_dir.glob("*.jsonl")) + list(data_dir.glob("*.json"))

    for path in paths:
        try:
            if path.suffix.lower() == ".jsonl":
                with path.open("r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except Exception:
                            continue

                        if isinstance(row, dict):
                            copied = dict(row)
                            copied["_source_file"] = path.name
                            rows.append(copied)

            elif path.suffix.lower() == ".json":
                data = json.loads(path.read_text(encoding="utf-8"))

                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            copied = dict(item)
                            copied["_source_file"] = path.name
                            rows.append(copied)

                elif isinstance(data, dict):
                    # Many JSON files are shaped like {"items": [...]} or {"faqs": [...]}.
                    found_nested_rows = False

                    for value in data.values():
                        if isinstance(value, list):
                            for item in value:
                                if isinstance(item, dict):
                                    copied = dict(item)
                                    copied["_source_file"] = path.name
                                    rows.append(copied)
                                    found_nested_rows = True

                    if not found_nested_rows:
                        copied = dict(data)
                        copied["_source_file"] = path.name
                        rows.append(copied)

        except Exception:
            continue

    return rows


def is_university_info_request(user_message: str) -> bool:
    """
    Detect questions that should be answered from the local university/faculty
    information files, not from ADK/model memory.
    """
    msg = _clean_ar_text(user_message)

    # Avoid stealing doctor-specific requests from the doctor agent.
    if any(k in msg for k in ["دكتور", "دكتوره", "مدرس", "مدرسه", "doctor", "instructor"]):
        return False

    # Avoid stealing study-plan or registration requests.
    if is_study_plan_request(user_message):
        return False

    if needs_available_courses_data(user_message):
        return False

    keywords = [
        "معلومات الجامعه",
        "معلومات الجامعة",
        "عن الجامعه",
        "عن الجامعة",
        "جامعة الشرق الاوسط",
        "جامعة الشرق الأوسط",
        "middle east university",
        "meu",
        "اتصل بنا",
        "تواصل",
        "التواصل",
        "كيف اتواصل",
        "كيف أتواصل",
        "رقم الجامعه",
        "رقم الجامعة",
        "ارقام الجامعه",
        "ارقام الجامعة",
        "هاتف الجامعه",
        "هاتف الجامعة",
        "تلفون الجامعه",
        "تلفون الجامعة",
        "بريد الجامعه",
        "بريد الجامعة",
        "ايميل الجامعه",
        "ايميل الجامعة",
        "الايميل",
        "الإيميل",
        "البريد الالكتروني",
        "البريد الإلكتروني",
        "عنوان الجامعه",
        "عنوان الجامعة",
        "موقع الجامعه",
        "موقع الجامعة",
        "مكان الجامعه",
        "مكان الجامعة",
        "وين الجامعه",
        "وين الجامعة",
        "اين تقع الجامعه",
        "أين تقع الجامعة",
        "القبول والتسجيل",
        "رقم القبول",
        "دائرة القبول",
        "كلية تكنولوجيا المعلومات",
        "معلومات الكليه",
        "معلومات الكلية",
        "contact",
        "phone",
        "email",
        "address",
        "location",
    ]

    return any(k in msg for k in keywords)


def _local_info_score(row: Dict[str, Any], query: str) -> int:
    q = _clean_ar_text(query)
    text = _clean_ar_text(_flatten_for_search(row))
    source = _clean_ar_text(row.get("_source_file", ""))

    if not q or not text:
        return 0

    score = 0

    if q in text:
        score += 30

    query_words = [w for w in q.split() if len(w) >= 2]
    for word in query_words:
        if word in text:
            score += 3

    # Prefer files that are likely to contain general info/FAQ/contact answers.
    preferred_source_words = [
        "faq", "faqs", "info", "information", "university", "general",
        "contact", "contacts", "meu", "college", "faculty", "qa", "questions",
        "اسئله", "أسئلة", "معلومات", "جامعه", "جامعة", "تواصل", "اتصال"
    ]
    if any(word in source for word in preferred_source_words):
        score += 8

    # Down-rank files that are usually not general university info.
    excluded_source_words = [
        "study_plan", "study", "plan", "courses", "course", "available",
        "doctor", "doctors", "schedule", "timetable", "sections"
    ]
    if any(word in source for word in excluded_source_words):
        score -= 8

    # Prefer Q/A and descriptive rows.
    preferred_fields = [
        "question_ar", "question", "answer_ar", "answer",
        "content_ar", "content", "description_ar", "description",
        "phone", "email", "address", "location", "title_ar", "title"
    ]
    if any(row.get(field) for field in preferred_fields):
        score += 6

    return max(score, 0)


def search_local_university_info(query: str, limit: int = 4) -> Dict[str, Any]:
    rows = _load_local_info_rows()

    if not rows:
        return {
            "found": False,
            "message": "لم أجد ملفات معلومات محلية داخل مجلد data.",
            "results": [],
        }

    scored = []
    for row in rows:
        score = _local_info_score(row, query)
        if score > 0:
            scored.append((score, row))

    scored.sort(key=lambda item: item[0], reverse=True)
    results = [row for _, row in scored[:limit]]

    if not results:
        return {
            "found": False,
            "message": "لم أجد جوابًا واضحًا داخل ملفات معلومات الجامعة المحلية.",
            "results": [],
        }

    return {
        "found": True,
        "message": f"وجدت {len(results)} نتيجة من ملفات معلومات الجامعة المحلية.",
        "results": results,
    }


def _format_local_info_row(row: Dict[str, Any], index: int) -> str:
    source = row.get("_source_file", "ملف محلي")

    question = (
        row.get("question_ar")
        or row.get("question")
        or row.get("title_ar")
        or row.get("title")
        or row.get("name_ar")
        or row.get("name")
        or ""
    )

    answer = (
        row.get("answer_ar")
        or row.get("answer")
        or row.get("content_ar")
        or row.get("content")
        or row.get("description_ar")
        or row.get("description")
        or ""
    )

    contact_parts = []
    for label, keys in [
        ("الهاتف", ["phone", "phones", "tel", "telephone", "mobile", "رقم", "هاتف"]),
        ("البريد الإلكتروني", ["email", "emails", "mail", "بريد", "ايميل"]),
        ("العنوان", ["address", "location", "عنوان", "مكان"]),
        ("الموقع الإلكتروني", ["website", "url", "link", "site", "موقع"]),
    ]:
        values = []
        for key in keys:
            value = row.get(key)
            if value:
                if isinstance(value, list):
                    values.extend(str(v) for v in value if v)
                else:
                    values.append(str(value))

        if values:
            contact_parts.append(f"- **{label}:** {', '.join(values)}")

    lines = []

    if question:
        lines.append(f"**{index}. {question}**")
    else:
        lines.append(f"**{index}. معلومة من ملف معلومات الجامعة**")

    if answer:
        lines.append(str(answer).strip())

    if contact_parts:
        lines.extend(contact_parts)

    if not answer and not contact_parts:
        clean_row = {
            k: v for k, v in row.items()
            if not str(k).startswith("_") and v not in (None, "", [])
        }
        lines.append(json.dumps(clean_row, ensure_ascii=False, indent=2))

    lines.append(f"_المصدر المحلي: {source}_")

    return "\n".join(lines)


def format_university_info_response(user_message: str) -> str:
    result = search_local_university_info(user_message)

    if not result.get("found"):
        return (
            f"{result.get('message')}\n\n"
            "تأكد أن ملف معلومات الجامعة موجود داخل مجلد `data` بصيغة JSON أو JSONL، "
            "وأن السؤال/الجواب مكتوبين بوضوح داخل الملف."
        )

    rows = result.get("results", [])

    lines = [
        "حسب ملف معلومات الجامعة المحلي عندي، هذه المعلومات الأقرب لسؤالك:",
        "",
    ]

    for i, row in enumerate(rows, start=1):
        lines.append(_format_local_info_row(row, i))
        lines.append("")

    return "\n".join(lines).strip()


def ask_orchestrator(user_message: str, ui_language: str) -> str:
    # 0) Study-plan requests are answered directly from study_plan_tools.
    # They do NOT require refreshing available registration courses.
    if is_study_plan_request(user_message) or is_study_plan_confirmation(user_message):
        return format_study_plan_response(user_message)

    # 0.5) University/faculty/contact/general MEU info is answered from local data files.
    # It does NOT require refreshing available registration courses.
    if is_university_info_request(user_message):
        return format_university_info_response(user_message)

    # 1) Requests that need loaded available-courses data must not continue before refresh.
    if needs_available_courses_data(user_message) and not courses_are_loaded_for_current_session():
        return mandatory_refresh_message()

    # 2) Available courses are shown directly from JSONL, without ADK.
    if is_available_courses_request(user_message):
        return format_available_courses_response(st.session_state.session_id)

    # 3) Bare schedule requests ask for preferences first, without ADK.
    if is_bare_schedule_request(user_message):
        return schedule_preferences_question()

    # 4) Otherwise route to ADK orchestrator.
    agent_message = build_agent_message(user_message, ui_language)

    import os
    if os.getenv("ORCHESTRATOR_URL"):
        return call_http_orchestrator(agent_message)
    return call_adk_web_orchestrator(agent_message)


# =========================================================
# Theme
# =========================================================

def apply_theme() -> None:
    html("""
    <style>
    :root {
        --meu-red: #8b0008;
        --meu-red-light: #a10b16;
        --ink: #161616;
        --muted: #666;
        --line: rgba(139, 0, 8, .18);
        --paper: rgba(255, 255, 255, .96);
        --soft: #fff7f8;
        --shadow: 0 18px 45px rgba(82, 0, 7, .10);
    }

    #MainMenu, footer {visibility: hidden;}

    html, body, [class*="css"] {
        font-family: "Segoe UI", "Tahoma", "Arial", sans-serif;
    }

    .stApp {
        color: var(--ink);
        background:
            radial-gradient(circle at 10% 10%, rgba(139,0,8,.06) 0 2px, transparent 3px),
            radial-gradient(circle at 92% 18%, rgba(139,0,8,.06) 0 2px, transparent 3px),
            linear-gradient(90deg, rgba(139,0,8,.045) 1px, transparent 1px),
            linear-gradient(180deg, rgba(139,0,8,.035) 1px, transparent 1px),
            linear-gradient(180deg, #fff 0%, #fffafa 60%, #fff 100%);
        background-size: 140px 140px, 155px 155px, 42px 42px, 42px 42px, 100% 100%;
    }

    .block-container {
        max-width: 1120px;
        padding-top: 1rem;
        padding-bottom: 5.5rem;
    }

    .meu-header {
        background: var(--paper);
        border: 1px solid rgba(139, 0, 8, .65);
        border-radius: 22px;
        box-shadow: var(--shadow);
        padding: 28px 34px 30px;
        text-align: center;
        margin-bottom: 18px;
    }

    .meu-logo-line {
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 18px;
        direction: ltr;
        margin-bottom: 16px;
    }

    .meu-mark {
        width: 92px;
        height: 58px;
        border: 1.6px solid var(--meu-red);
        border-radius: 2px;
        background:
            linear-gradient(45deg, transparent 42%, var(--meu-red) 43%, var(--meu-red) 46%, transparent 47%),
            linear-gradient(-45deg, transparent 42%, var(--meu-red) 43%, var(--meu-red) 46%, transparent 47%);
        background-size: 20px 20px;
        opacity: .9;
    }

    .meu-word {
        color: var(--meu-red);
        font-size: clamp(42px, 5vw, 62px);
        font-weight: 950;
        letter-spacing: -.06em;
        line-height: .9;
        padding-right: 18px;
        border-right: 2px solid rgba(139, 0, 8, .15);
    }

    .uni-text {text-align: left; line-height: 1.1;}
    .uni-ar {font-weight: 900; font-size: clamp(16px, 2vw, 23px); direction: rtl; text-align: right;}
    .uni-en {font-weight: 900; font-size: clamp(15px, 2vw, 22px); letter-spacing: .02em;}
    .uni-location {font-weight: 700; color: #666; font-size: 12px; text-align: center; margin-top: 3px;}

    .assistant-title {
        color: var(--meu-red);
        font-size: clamp(26px, 4vw, 46px);
        font-weight: 850;
        letter-spacing: .015em;
        line-height: 1.1;
        margin-top: 8px;
    }

    .assistant-subtitle {
        margin: 12px auto 0;
        color: #333;
        font-size: clamp(14px, 1.8vw, 19px);
        font-weight: 600;
        max-width: 760px;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 14px;
    }

    .assistant-subtitle::before,
    .assistant-subtitle::after {
        content: "";
        width: 70px;
        height: 1px;
        background: var(--meu-red);
        opacity: .48;
    }

    .chat-card {
        background: var(--paper);
        border: 1px solid rgba(139, 0, 8, .35);
        border-radius: 22px;
        box-shadow: 0 12px 34px rgba(82, 0, 7, .08);
        padding: 22px 24px;
        margin-top: 14px;
    }

    .chat-heading {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 16px;
        padding-bottom: 14px;
        margin-bottom: 12px;
        border-bottom: 1px solid rgba(139, 0, 8, .12);
    }

    .chat-title {
        color: var(--meu-red);
        font-size: 22px;
        font-weight: 850;
        margin: 0;
    }

    .chat-note {
        color: var(--muted);
        font-size: 13px;
        margin-top: 4px;
    }

    .status-pill {
        border: 1px solid rgba(139,0,8,.22);
        background: #fff;
        color: var(--meu-red);
        border-radius: 999px;
        padding: 8px 12px;
        font-size: 12px;
        font-weight: 700;
        white-space: nowrap;
    }

    section[data-testid="stSidebar"] {
        background: #f1f3f6;
        border-right: 1px solid rgba(139,0,8,.12);
    }

    div[data-testid="stSidebarContent"] {
        padding-top: 1.5rem;
    }

    .sidebar-card {
        background: white;
        border: 1px solid rgba(139,0,8,.22);
        border-radius: 18px;
        padding: 16px;
        margin-bottom: 18px;
        box-shadow: 0 8px 24px rgba(82,0,7,.06);
    }

    .sidebar-title {
        color: var(--meu-red);
        font-weight: 850;
        font-size: 17px;
        margin-bottom: 8px;
    }

    .sidebar-text {
        color: #444;
        font-size: 13px;
        line-height: 1.7;
    }

    .stButton > button {
        background: var(--meu-red) !important;
        color: white !important;
        border: 0 !important;
        border-radius: 12px !important;
        font-weight: 800 !important;
        padding: .65rem 1rem !important;
        box-shadow: 0 9px 18px rgba(139, 0, 8, .18);
    }

    .stButton > button:hover {
        background: var(--meu-red-light) !important;
        color: white !important;
        transform: translateY(-1px);
    }

    .stTextInput input,
    .stTextArea textarea {
        border: 1px solid rgba(139, 0, 8, .28) !important;
        border-radius: 12px !important;
        box-shadow: none !important;
        background: white !important;
    }

    .stTextInput input:focus,
    .stTextArea textarea:focus {
        border: 1.5px solid var(--meu-red) !important;
        box-shadow: 0 0 0 3px rgba(139,0,8,.08) !important;
    }

    div[data-testid="stChatMessage"] {
        background: transparent;
    }

    .stChatInput {
        background: rgba(255,255,255,.88);
        backdrop-filter: blur(10px);
    }

    @media (max-width: 760px) {
        .meu-header {padding: 22px 18px;}
        .meu-logo-line {gap: 12px; flex-wrap: wrap;}
        .assistant-subtitle::before,
        .assistant-subtitle::after {display: none;}
        .chat-heading {align-items: flex-start; flex-direction: column;}
    }
    </style>
    """)


def tr(key: str) -> str:
    lang = st.session_state.get("ui_lang", "ar")
    text = {
        "ar": {
            "sidebar_title": "بوابة الطالب",
            "sidebar_text": "أدخل الرقم الجامعي وكلمة المرور لتحديث المواد المتاحة لحسابك. بعد ذلك اسأل المساعد مباشرة داخل الشات.",
            "student_id": "الرقم الجامعي",
            "password": "كلمة المرور",
            "fetch": "تحديث المواد المتاحة",
            "missing_credentials": "أدخل الرقم الجامعي وكلمة المرور أولاً.",
            "fetching": "جاري تحديث المواد من بوابة الطالب...",
            "success": "تم تحديث المواد المتاحة بنجاح.",
            "failed": "تعذر تحديث المواد. تأكد من بيانات الدخول أو حاول لاحقاً.",
            "status_title": "حالة الطالب",
            "ready": "جاهز للمحادثة",
            "not_updated": "لم يتم تحديث المواد بعد",
            "courses": "مادة متاحة",
            "title": "IT Intelligent Assistant",
            "subtitle": "مساعد أكاديمي ذكي لطلاب كلية تكنولوجيا المعلومات",
            "chat_title": "محادثة الطالب",
            "chat_note": "اكتب سؤالك بشكل طبيعي. المساعد الذكي سيختار الإيجنت المناسب للإجابة.",
            "placeholder": "اكتب سؤالك هنا...",
            "welcome": "أهلاً! أنا مساعد ذكي مخصص لطلاب كلية تكنولوجيا المعلومات في جامعة الشرق الأوسط. بقدر أساعدك في المواد المتاحة، بناء الجدول، تعديل الجدول، معلومات الدكاترة، الخطط الدراسية، المعدل، والأسئلة العامة.",
            "orchestrator_error": "الأوركستريتور غير متصل حالياً. شغّل خدمة الإيجنت ثم جرّب مرة ثانية.",
            "language": "اللغة",
            "delete_session": "حذف بيانات الجلسة",
            "deleted": "تم حذف بيانات الجلسة المؤقتة.",
            "sensitive_warning": "لا ترسل كلمة المرور أو المفاتيح داخل الشات. استخدم خانات بوابة الطالب في القائمة الجانبية فقط.",
            "hidden_sensitive_message": "[تم إخفاء رسالة تحتوي على بيانات حساسة]",
        },
        "en": {
            "sidebar_title": "Student Portal",
            "sidebar_text": "Enter your student ID and password to refresh your available courses. Then ask the assistant directly in chat.",
            "student_id": "Student ID",
            "password": "Password",
            "fetch": "Refresh available courses",
            "missing_credentials": "Enter your student ID and password first.",
            "fetching": "Refreshing courses from the student portal...",
            "success": "Available courses were refreshed successfully.",
            "failed": "Could not refresh courses. Check your credentials or try again later.",
            "status_title": "Student Status",
            "ready": "Ready for chat",
            "not_updated": "Courses not refreshed yet",
            "courses": "available courses",
            "title": "IT Intelligent Assistant",
            "subtitle": "Smart Academic Assistant for IT Students",
            "chat_title": "Student Chat",
            "chat_note": "Ask naturally. The intelligent assistant will choose the right agent to answer.",
            "placeholder": "Type your question here...",
            "welcome": "Welcome! I am an intelligent assistant for MEU Faculty of Information Technology students. I can help with available courses, schedules, schedule changes, doctor information, study plans, GPA, and general academic questions.",
            "orchestrator_error": "The orchestrator is not connected right now. Start the agent service and try again.",
            "language": "Language",
            "delete_session": "Delete session data",
            "deleted": "Temporary session data deleted.",
            "sensitive_warning": "Do not send passwords or keys in chat. Use the sidebar portal fields only.",
            "hidden_sensitive_message": "[A message containing sensitive data was hidden]",
        },
    }
    return text[lang][key]


def render_header() -> None:
    html(f"""
    <div class="meu-header">
        <div class="meu-logo-line">
            <div class="meu-mark"></div>
            <div class="meu-word">MEU</div>
            <div class="uni-text">
                <div class="uni-ar">جامعة الشرق الأوسط</div>
                <div class="uni-en">MIDDLE EAST UNIVERSITY</div>
                <div class="uni-location">Amman - Jordan</div>
            </div>
        </div>
        <div class="assistant-title">{escape(tr('title'))}</div>
        <div class="assistant-subtitle">{escape(tr('subtitle'))}</div>
    </div>
    """)


def render_chat_shell(status_label: str) -> None:
    html(f"""
    <div class="chat-card">
        <div class="chat-heading">
            <div>
                <h2 class="chat-title">{escape(tr('chat_title'))}</h2>
                <div class="chat-note">{escape(tr('chat_note'))}</div>
            </div>
            <div class="status-pill">{escape(status_label)}</div>
        </div>
    """)


def close_chat_shell() -> None:
    html("</div>")


def sanitize_assistant_text(text: str) -> str:
    """
    Remove internal/tool/debug blocks that should never be shown to the student.
    """
    text = text or ""

    # Remove agent routing / selection reasoning that should never be shown to students.
    text = re.sub(
        r"Choosing between.*?(?:Therefore,.*?handle this request\.?)",
        "",
        text,
        flags=re.S | re.I,
    )

    text = re.sub(
        r"^\s*Choosing between.*$",
        "",
        text,
        flags=re.M | re.I,
    )

    text = re.sub(
        r"^\s*The .* agent is .* suitable.*$",
        "",
        text,
        flags=re.M | re.I,
    )

    text = re.sub(
        r"^\s*Therefore, .* suitable .* handle this request.*$",
        "",
        text,
        flags=re.M | re.I,
    )

    text = text.replace("meu_agent_v3_agent_ready", "")
    text = text.replace("meu_agent_v2_agent_ready", "")
    text = text.replace("doctor_agent", "")
    text = text.replace("schedule_builder_agent", "")


    # Remove bracketed code/debug blocks
    text = re.sub(r"\[UI_CODE\].*?\[/UI_CODE\]", "", text, flags=re.S | re.I)
    text = re.sub(r"\[TOOL_CODE\].*?\[/TOOL_CODE\]", "", text, flags=re.S | re.I)
    text = re.sub(r"\[DEBUG\].*?\[/DEBUG\]", "", text, flags=re.S | re.I)

    # Remove ADK/tool-call traces like:
    # [schedule_builder_agent] called tool get_available_courses with parameters: {...}
    text = re.sub(
        r"^\s*\[[^\]]+\]\s+called\s+tool\s+.*$",
        "",
        text,
        flags=re.M | re.I,
    )

    # Remove any remaining one-line tool traces
    text = re.sub(
        r"^\s*called\s+tool\s+.*$",
        "",
        text,
        flags=re.M | re.I,
    )

    # Remove accidental Python/API debug lines
    text = re.sub(r"^\s*print\(.*?\)\s*$", "", text, flags=re.M)
    text = re.sub(r"^\s*default_api\..*$", "", text, flags=re.M)

    # Clean excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    return text



def render_assistant_content(content: str) -> None:
    """
    Render assistant messages and display doctor images inside the chat.

    Supported hidden marker from the agent:
    [DOCTOR_IMAGE:https://example.com/image.jpg]

    Also supports Markdown images:
    ![Doctor Image](https://example.com/image.jpg)

    The image URL is removed from the visible text and rendered using st.image().
    """
    text = sanitize_assistant_text(content or "")
    image_urls: List[str] = []

    # 1) Hidden marker: [DOCTOR_IMAGE:url]
    marker_pattern = r"\[DOCTOR_IMAGE:\s*(.*?)\s*\]"
    marker_urls = re.findall(marker_pattern, text, flags=re.IGNORECASE)
    image_urls.extend(marker_urls)
    text = re.sub(marker_pattern, "", text, flags=re.IGNORECASE).strip()

    # 2) Markdown image: ![alt](url)
    markdown_image_pattern = r"!\[[^\]]*\]\((.*?)\)"
    markdown_urls = re.findall(markdown_image_pattern, text)
    image_urls.extend(markdown_urls)
    text = re.sub(markdown_image_pattern, "", text).strip()

    # Clean extra blank lines after removing image markers
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if text:
        st.markdown(text)

    # Render images inside chat without showing raw URLs
    seen = set()
    for raw_url in image_urls:
        url = (raw_url or "").strip().strip("<>").strip()

        if not url or url in seen:
            continue

        seen.add(url)

        try:
            st.image(url, width=220)
        except Exception:
            # Do not expose the raw URL; show a clean message only.
            if st.session_state.get("ui_lang", "ar") == "ar":
                st.info("الصورة متاحة، لكن تعذر عرضها داخل الواجهة حاليًا.")
            else:
                st.info("The image is available, but it could not be displayed in the UI right now.")


# =========================================================
# App state
# =========================================================

apply_theme()
ensure_session_id()

if "ui_lang" not in st.session_state:
    st.session_state.ui_lang = "ar"

# This flag is intentionally separate from the JSONL file on disk.
# It prevents stale files from older runs from bypassing the required refresh step.
if "courses_refreshed_this_session" not in st.session_state:
    st.session_state.courses_refreshed_this_session = False

if "messages" not in st.session_state:
    st.session_state.messages = [
        {"role": "assistant", "content": tr("welcome")}
    ]


# =========================================================
# Sidebar: only portal credentials + language
# =========================================================

with st.sidebar:
    html(f"""
    <div class="sidebar-card">
        <div class="sidebar-title">{escape(tr('sidebar_title'))}</div>
        <div class="sidebar-text">{escape(tr('sidebar_text'))}</div>
    </div>
    """)

    lang_choice = st.selectbox(
        tr("language"),
        options=["العربية", "English"],
        index=0 if st.session_state.ui_lang == "ar" else 1,
        label_visibility="collapsed",
    )
    st.session_state.ui_lang = "ar" if lang_choice == "العربية" else "en"

    student_id = st.text_input(tr("student_id"), key="student_id_input")
    password = st.text_input(tr("password"), type="password", key="student_password_input")

    if st.button(tr("fetch"), use_container_width=True):
        if not student_id.strip() or not password.strip():
            st.warning(tr("missing_credentials"))
        else:
            with st.spinner(tr("fetching")):
                result = load_mock_available_courses(
                    session_id=st.session_state.session_id
                )

            if result.get("status") == "SUCCESS_AVAILABLE_COURSES":
                st.session_state.courses_refreshed_this_session = True
                count = result.get("courses_count", len(result.get("courses", []) or []))
                msg = f"{tr('success')} ({count} {tr('courses')})"
                st.success(msg)
                st.session_state.messages.append({"role": "assistant", "content": msg})
            else:
                st.session_state.courses_refreshed_this_session = False
                msg = result.get("message") or tr("failed")
                st.error(msg)
                st.session_state.messages.append({"role": "assistant", "content": msg})

    st.divider()

    courses_refreshed = bool(st.session_state.get("courses_refreshed_this_session", False))
    status = load_portal_status(st.session_state.session_id) if courses_refreshed else {}
    payload = get_live_courses_payload(st.session_state.session_id) if courses_refreshed else {}
    count = payload.get("courses_count") or len(payload.get("courses", []) or [])
    status_text = tr("ready") if courses_refreshed and count else tr("not_updated")

    html(f"""
    <div class="sidebar-card">
        <div class="sidebar-title">{escape(tr('status_title'))}</div>
        <div class="sidebar-text">{escape(status_text)}</div>
        <div class="sidebar-text">{count} {escape(tr('courses'))}</div>
    </div>
    """)

    if st.button(tr("delete_session"), use_container_width=True):
        delete_session_files(st.session_state.session_id)
        st.session_state.clear()
        st.success(tr("deleted"))
        st.rerun()


# =========================================================
# Main Chat UI
# =========================================================

render_header()

courses_refreshed = bool(st.session_state.get("courses_refreshed_this_session", False))
payload = get_live_courses_payload(st.session_state.session_id) if courses_refreshed else {}
course_count = payload.get("courses_count") or len(payload.get("courses", []) or [])
status_label = f"{course_count} {tr('courses')}" if courses_refreshed and course_count else tr("not_updated")

render_chat_shell(status_label)

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg["role"] == "assistant":
            render_assistant_content(msg["content"])
        else:
            st.markdown(msg["content"])

prompt = st.chat_input(tr("placeholder"))

if prompt:
    if contains_sensitive_login_data(prompt):
        safe_user_message = tr("hidden_sensitive_message")
        answer = tr("sensitive_warning")

        st.session_state.messages.append({"role": "user", "content": safe_user_message})
        st.session_state.messages.append({"role": "assistant", "content": answer})
        st.rerun()

    st.session_state.messages.append({"role": "user", "content": prompt})

    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..." if st.session_state.ui_lang == "en" else "جاري التفكير..."):
            try:
                answer = ask_orchestrator(prompt, st.session_state.ui_lang)
            except OrchestratorError as exc:
                answer = f"{tr('orchestrator_error')}\n\n`{exc}`"
            except Exception as exc:
                answer = f"{tr('orchestrator_error')}\n\n`{type(exc).__name__}: {exc}`"

        render_assistant_content(answer)

    st.session_state.messages.append({"role": "assistant", "content": answer})
    st.rerun()

close_chat_shell()