import re
from difflib import SequenceMatcher
from pathlib import Path
from tools.jsonl_loader import load_jsonl


BASE_DIR = Path(__file__).resolve().parents[1]
DOCTORS_FILE = BASE_DIR / "data" / "doctors.jsonl"


STOP_WORDS = {
    # Arabic
    "مين", "من", "هو", "هي", "عن", "احكيلي", "احكي", "اعطيني", "معلومات",
    "الدكتور", "الدكتوره", "دكتور", "دكتوره", "الدكتورة", "دكتورة",
    "استاذ", "استاذه", "الأستاذ", "الأستاذة", "بروفيسور",
    "شو", "ما", "هو", "قسم", "تخصص",

    # English
    "who", "is", "the", "tell", "me", "about", "doctor", "dr", "dr.",
    "professor", "prof", "prof.", "information", "info",
}


def normalize_text(text: str) -> str:
    text = str(text or "").strip().lower()

    # Arabic normalization
    text = text.replace("أ", "ا")
    text = text.replace("إ", "ا")
    text = text.replace("آ", "ا")
    text = text.replace("ى", "ي")
    text = text.replace("ة", "ه")
    text = text.replace("ؤ", "و")
    text = text.replace("ئ", "ي")

    # Remove Arabic diacritics
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)

    # Remove punctuation
    text = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text)

    # Remove extra spaces
    text = re.sub(r"\s+", " ", text).strip()

    return text


def clean_query(text: str) -> str:
    text = normalize_text(text)
    words = []

    for word in text.split():
        if word not in STOP_WORDS:
            words.append(word)

    return " ".join(words).strip()


def doctor_search_text(row: dict) -> str:
    """
    Collect searchable fields from one doctor row.
    """
    fields = [
        row.get("name", ""),
        row.get("name_ar", ""),
        row.get("name_en", ""),
        row.get("department", ""),
        row.get("department_ar", ""),
        row.get("specialization", ""),
        row.get("specialization_ar", ""),
        row.get("academic_rank", ""),
        row.get("academic_rank_ar", ""),
        row.get("position", ""),
        row.get("position_ar", ""),
        row.get("research_interests", ""),
    ]

    return normalize_text(" ".join(str(x) for x in fields if x))


def score_match(query: str, row: dict) -> float:
    """
    Higher score = better match.
    """
    q = clean_query(query)
    if not q:
        return 0

    search_text = doctor_search_text(row)

    name_ar = normalize_text(row.get("name_ar", ""))
    name_en = normalize_text(row.get("name_en", ""))
    name_general = normalize_text(row.get("name", ""))

    names = [name_ar, name_en, name_general]

    score = 0.0

    # Strong exact/substring match in names
    for name in names:
        if not name:
            continue

        if q == name:
            score += 100

        if q in name:
            score += 80

        if name in q:
            score += 70

    q_words = set(q.split())
    search_words = set(search_text.split())

    # Word overlap
    overlap = q_words.intersection(search_words)
    score += len(overlap) * 15

    # Name word overlap is more important
    for name in names:
        name_words = set(name.split())
        name_overlap = q_words.intersection(name_words)
        score += len(name_overlap) * 25

    # Fuzzy ratio against names
    for name in names:
        if name:
            ratio = SequenceMatcher(None, q, name).ratio()
            score += ratio * 30

    return score


def search_doctors(query: str, limit: int = 5) -> dict:
    """
    Google-like search inside doctors.jsonl.
    Returns top matching doctors with scores.
    """
    cleaned = clean_query(query)

    if not cleaned:
        return {
            "found": False,
            "query": query,
            "cleaned_query": cleaned,
            "matches": [],
            "message": "أدخل اسم الدكتور أو جزء من الاسم للبحث.",
        }

    if not DOCTORS_FILE.exists():
        return {
            "found": False,
            "query": query,
            "cleaned_query": cleaned,
            "matches": [],
            "message": f"ملف بيانات الأطباء غير موجود: {DOCTORS_FILE}",
        }

    rows = load_jsonl(str(DOCTORS_FILE))

    scored = []
    for row in rows:
        score = score_match(cleaned, row)
        if score > 0:
            scored.append({
                "score": round(score, 2),
                "doctor": row,
            })

    scored.sort(key=lambda x: x["score"], reverse=True)

    # Keep only strong-ish results
    matches = [x for x in scored if x["score"] >= 35][:limit]

    if not matches:
        return {
            "found": False,
            "query": query,
            "cleaned_query": cleaned,
            "matches": [],
            "message": "لم أجد نتيجة مطابقة في ملف الدكاترة الحالي.",
        }

    return {
        "found": True,
        "query": query,
        "cleaned_query": cleaned,
        "matches": matches,
        "message": "تم العثور على نتائج مطابقة.",
    }


def get_doctor_info(name: str) -> dict:
    """
    Main tool used by the agent.
    It searches intelligently inside data/doctors.jsonl and returns the best match.
    """
    result = search_doctors(name, limit=3)

    if not result.get("found"):
        return {
            "found": False,
            "message": result.get("message", "لم أجد هذا الدكتور في ملف الدكاترة المتوفر."),
            "query": result.get("query"),
            "cleaned_query": result.get("cleaned_query"),
            "matches": [],
        }

    best = result["matches"][0]

    return {
        "found": True,
        "doctor": best["doctor"],
        "score": best["score"],
        "query": result["query"],
        "cleaned_query": result["cleaned_query"],
        "message": "تم العثور على أقرب نتيجة مطابقة.",
        "other_matches": result["matches"][1:],
    }