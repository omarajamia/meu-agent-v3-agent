import json
import re
import uuid
from html import escape
from textwrap import dedent
from typing import Any, Dict, List, Optional

import requests
import streamlit as st
from dotenv import load_dotenv

from tools.live_registration_scraper import scrape_student_available_courses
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


# =========================================================
# Orchestrator bridge
# =========================================================

class OrchestratorError(Exception):
    pass


def build_agent_message(user_message: str, ui_language: str) -> str:
    """
    The UI does not decide the answer.
    It only adds minimal session context so the orchestrator can use the correct tools/files.
    """
    sid = st.session_state.session_id
    portal_status = load_portal_status(sid)
    live_payload = get_live_courses_payload(sid)
    courses_count = live_payload.get("courses_count") or len(live_payload.get("courses", []) or [])

    preferred_language = "Arabic" if ui_language == "ar" else "English"

    return f"""
[UI_CONTEXT]
student_session_id: {sid}
preferred_response_language: {preferred_language}
portal_status: {portal_status.get('status', 'NO_STATUS')}
available_courses_count: {courses_count}

Instructions for the orchestrator:
- You are the MEU IT Academic Advisor multi-agent orchestrator.
- Decide which specialized agent/tool should answer: course registration, GPA advisor, doctor info, study plan, schedule tools, or FAQ.
- Do not ask the student to use page tabs or buttons.
- Use the session_id above when tools need the student's temporary live courses file.
- Never ask the student for password.
- Never ask the student for session_id.
- The student university ID is not the session_id.
- If available_courses_count is 0, tell the student to refresh available courses from the sidebar first.
- Do not actually register courses on the university portal. Only suggest schedules.
- Build schedules only from the temporary JSONL file for the provided session_id.
- Do not invent available courses or prerequisites.
- Answer clearly and naturally in the student's language unless preferred_response_language is explicitly needed.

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
      ADK_APP_NAME=it_academic_chatbot
      ADK_USER_ID=streamlit_student
    """
    import os

    base_url = normalize_api_url(os.getenv("ADK_WEB_URL", "http://127.0.0.1:8000"))
    app_name = os.getenv("ADK_APP_NAME", "it_academic_chatbot")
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


def ask_orchestrator(user_message: str, ui_language: str) -> str:
    agent_message = build_agent_message(user_message, ui_language)

    # If a custom API is configured, use it first. Otherwise use ADK web.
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

    #MainMenu, header, footer {visibility: hidden;}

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
            "welcome": "أهلاً! اسألني عن المواد، بناء الجدول، الخطة الدراسية، المعدل، أو معلومات الدكاترة.",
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
            "welcome": "Welcome! Ask me about courses, schedules, study plans, GPA, or doctors information.",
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


def render_assistant_content(content: str) -> None:
    """
    Render assistant messages and display doctor images inside the chat.

    Supported hidden marker from the agent:
    [DOCTOR_IMAGE:https://example.com/image.jpg]

    Also supports Markdown images:
    ![Doctor Image](https://example.com/image.jpg)

    The image URL is removed from the visible text and rendered using st.image().
    """
    text = content or ""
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
                result = scrape_student_available_courses(
                    student_id=student_id.strip(),
                    password=password,
                    session_id=st.session_state.session_id,
                    headless=True,
                )

            if result.get("status") == "SUCCESS_AVAILABLE_COURSES":
                count = result.get("courses_count", len(result.get("courses", []) or []))
                msg = f"{tr('success')} ({count} {tr('courses')})"
                st.success(msg)
                st.session_state.messages.append({"role": "assistant", "content": msg})
            else:
                msg = result.get("message") or tr("failed")
                st.error(msg)
                st.session_state.messages.append({"role": "assistant", "content": msg})

    st.divider()

    status = load_portal_status(st.session_state.session_id)
    payload = get_live_courses_payload(st.session_state.session_id)
    count = payload.get("courses_count") or len(payload.get("courses", []) or [])
    status_text = tr("ready") if count else tr("not_updated")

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

payload = get_live_courses_payload(st.session_state.session_id)
course_count = payload.get("courses_count") or len(payload.get("courses", []) or [])
status_label = f"{course_count} {tr('courses')}" if course_count else tr("not_updated")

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