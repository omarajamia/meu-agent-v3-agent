import json
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
UNIVERSITY_INFO_FILE = BASE_DIR / "data" / "university_info.jsonl"


def _normalize(text: str) -> str:
    text = str(text or "").strip().lower()
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    text = text.replace("ؤ", "و").replace("ئ", "ي")
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)
    text = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _load_rows() -> list[dict]:
    if not UNIVERSITY_INFO_FILE.exists():
        return []

    rows = []
    with UNIVERSITY_INFO_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def search_university_info(query: str) -> dict:
    """
    Search local general information about Middle East University.
    Use for questions about MEU in general, location, faculties,
    admission, fees, scholarships, e-learning, Edugate, student guide,
    contact info, and IT faculty overview.
    """
    rows = _load_rows()
    q = _normalize(query)

    if not rows:
        return {
            "found": False,
            "message": "university_info.jsonl is missing or empty.",
            "results": [],
        }

    scored = []

    for row in rows:
        text = " ".join([
            row.get("topic", ""),
            row.get("question_ar", ""),
            row.get("answer_ar", ""),
            " ".join(row.get("keywords_ar", [])) if isinstance(row.get("keywords_ar"), list) else str(row.get("keywords_ar", "")),
        ])

        ntext = _normalize(text)
        score = 0

        if q and q in ntext:
            score += 10

        for word in q.split():
            if len(word) >= 2 and word in ntext:
                score += 1

        if score > 0:
            scored.append((score, row))

    scored.sort(key=lambda x: x[0], reverse=True)

    if not scored:
        return {
            "found": True,
            "message": "No exact match found. Returned general overview.",
            "results": [rows[0]],
        }

    return {
        "found": True,
        "message": "University information found.",
        "results": [row for _, row in scored[:3]],
    }
