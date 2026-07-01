import json
import re
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
STUDY_PLANS_FILE = BASE_DIR / "data" / "study_plans.jsonl"


def _load_study_plan_rows() -> list[dict]:
    if not STUDY_PLANS_FILE.exists():
        return []

    rows = []
    with STUDY_PLANS_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass

    return rows


def _normalize(text: str) -> str:
    text = str(text or "").strip().lower()

    # Arabic normalization
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    text = text.replace("ؤ", "و").replace("ئ", "ي")

    # Remove diacritics
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)

    # Remove punctuation
    text = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text)

    # Normalize spaces
    text = re.sub(r"\s+", " ", text).strip()

    return text


def _program_id_from_query(program: str) -> str:
    q = _normalize(program)

    aliases = {
        "data_ai": [
            "ai",
            "artificial intelligence",
            "data science",
            "data science and artificial intelligence",
            "علم البيانات والذكاء الاصطناعي",
            "علم البيانات",
            "الذكاء الاصطناعي",
            "ذكاء اصطناعي",
            "ذكاء",
        ],
        "computer_science": [
            "cs",
            "computer science",
            "علم الحاسوب",
            "علوم الحاسوب",
            "حاسوب",
        ],
        "software_engineering": [
            "se",
            "software engineering",
            "هندسه البرمجيات",
            "هندسة البرمجيات",
            "برمجيات",
        ],
        "cybersecurity": [
            "cyber",
            "cybersecurity",
            "cyber security",
            "الامن السيبراني",
            "الأمن السيبراني",
            "امن سيبراني",
            "سيبراني",
        ],
        "cis": [
            "cis",
            "computer information systems",
            "information systems",
            "نظم المعلومات الحاسوبيه",
            "نظم المعلومات الحاسوبية",
            "نظم المعلومات",
        ],
    }

    for program_id, names in aliases.items():
        for name in names:
            n = _normalize(name)
            if n and (n in q or q in n):
                return program_id

    return ""


def list_it_programs() -> dict:
    """
    List available IT Faculty programs from data/study_plans.jsonl.
    """
    rows = _load_study_plan_rows()

    if not rows:
        return {
            "found": False,
            "message": "Study plan file was not found or is empty.",
            "programs": [],
        }

    programs = {}

    for row in rows:
        program_id = row.get("program_id", "")
        program_name_ar = row.get("program_name_ar", "")
        program_name_en = row.get("program_name_en", "")

        key = program_id or program_name_ar or program_name_en

        if key not in programs:
            programs[key] = {
                "program_id": program_id,
                "program_name_ar": program_name_ar,
                "program_name_en": program_name_en,
                "courses_count": 0,
            }

        programs[key]["courses_count"] += 1

    return {
        "found": True,
        "count": len(programs),
        "programs": list(programs.values()),
        "message": "IT programs found.",
    }


def find_study_plan_courses(
    program: str = "",
    year: int | None = None,
    semester: int | None = None,
) -> dict:
    """
    Find study plan courses from data/study_plans.jsonl.
    program can be Arabic or English:
    علم الحاسوب, علوم الحاسوب, Computer Science,
    الذكاء الاصطناعي, علم البيانات, Cybersecurity, Software Engineering...
    """
    rows = _load_study_plan_rows()

    if not rows:
        return {
            "found": False,
            "message": "Study plan file was not found or is empty.",
            "courses": [],
        }

    query = _normalize(program)
    selected_program_id = _program_id_from_query(program)

    results = []

    for row in rows:
        row_program_id = _normalize(row.get("program_id", ""))
        row_program_ar = _normalize(row.get("program_name_ar", ""))
        row_program_en = _normalize(row.get("program_name_en", ""))

        program_match = True

        if query:
            # Match by detected program_id first
            program_match = False

            if selected_program_id and row_program_id == _normalize(selected_program_id):
                program_match = True

            # Match by Arabic/English program name
            if query in row_program_ar or query in row_program_en:
                program_match = True

            # Extra fallback: if row program name contains known words
            if selected_program_id == "computer_science":
                if "حاسوب" in row_program_ar or "computer science" in row_program_en:
                    program_match = True

            elif selected_program_id == "data_ai":
                if "ذكاء" in row_program_ar or "بيانات" in row_program_ar or "artificial" in row_program_en or "data" in row_program_en:
                    program_match = True

            elif selected_program_id == "software_engineering":
                if "برمجيات" in row_program_ar or "software" in row_program_en:
                    program_match = True

            elif selected_program_id == "cybersecurity":
                if "سيبراني" in row_program_ar or "cyber" in row_program_en:
                    program_match = True

            elif selected_program_id == "cis":
                if "نظم المعلومات" in row_program_ar or "information systems" in row_program_en:
                    program_match = True

        if not program_match:
            continue

        if year is not None:
            try:
                if int(row.get("recommended_year") or 0) != int(year):
                    continue
            except Exception:
                continue

        if semester is not None:
            try:
                if int(row.get("recommended_semester") or 0) != int(semester):
                    continue
            except Exception:
                continue

        results.append(row)

    if not results:
        return {
            "found": False,
            "message": "No matching study plan courses were found.",
            "program": program,
            "selected_program_id": selected_program_id,
            "courses": [],
        }

    return {
        "found": True,
        "count": len(results),
        "program": program,
        "selected_program_id": selected_program_id,
        "courses": results,
        "message": "Study plan courses found.",
    }