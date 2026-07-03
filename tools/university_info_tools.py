import json
import re
from pathlib import Path
from typing import Any, Dict, List


DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _normalize(text: str) -> str:
    text = str(text or "").strip().lower()
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ة", "ه")
    text = text.replace("ى", "ي")
    text = re.sub(r"\s+", " ", text)
    return text


def _flatten(value: Any) -> str:
    if value is None:
        return ""

    if isinstance(value, str):
        return value

    if isinstance(value, (int, float, bool)):
        return str(value)

    if isinstance(value, list):
        return " ".join(_flatten(x) for x in value)

    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())

    return str(value)


def _load_rows() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    if not DATA_DIR.exists():
        return rows

    for path in list(DATA_DIR.glob("*.jsonl")) + list(DATA_DIR.glob("*.json")):
        try:
            if path.suffix == ".jsonl":
                with path.open("r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                            if isinstance(row, dict):
                                row["_source_file"] = path.name
                                rows.append(row)
                        except Exception:
                            pass

            elif path.suffix == ".json":
                data = json.loads(path.read_text(encoding="utf-8"))

                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            item["_source_file"] = path.name
                            rows.append(item)

                elif isinstance(data, dict):
                    # If the JSON has a list inside, index that list too.
                    added = False
                    for value in data.values():
                        if isinstance(value, list):
                            for item in value:
                                if isinstance(item, dict):
                                    item["_source_file"] = path.name
                                    rows.append(item)
                                    added = True

                    if not added:
                        data["_source_file"] = path.name
                        rows.append(data)

        except Exception:
            continue

    return rows


def search_university_info(query: str, limit: int = 5) -> Dict[str, Any]:
    """
    Search local university/faculty/FAQ JSON/JSONL files.
    This prevents the assistant from inventing answers or telling the student
    to check the website when the answer exists locally.
    """
    q = _normalize(query)

    if not q:
        return {
            "found": False,
            "message": "لم يتم إدخال سؤال واضح للبحث في معلومات الجامعة.",
            "results": [],
        }

    rows = _load_rows()

    if not rows:
        return {
            "found": False,
            "message": "لم أجد ملفات معلومات محلية داخل مجلد data.",
            "results": [],
        }

    query_words = [w for w in q.split() if len(w) >= 2]

    scored = []

    for row in rows:
        text = _normalize(_flatten(row))
        score = 0

        if q in text:
            score += 10

        for word in query_words:
            if word in text:
                score += 1

        # Boost common university info fields.
        source_name = _normalize(row.get("_source_file", ""))
        if any(key in source_name for key in ["faq", "info", "university", "meu", "contact", "general"]):
            score += 2

        if score > 0:
            scored.append((score, row))

    scored.sort(key=lambda x: x[0], reverse=True)

    results = [row for _, row in scored[:limit]]

    if not results:
        return {
            "found": False,
            "message": "المعلومة غير موجودة بوضوح في ملفات معلومات الجامعة المحلية.",
            "results": [],
        }

    return {
        "found": True,
        "message": f"وجدت {len(results)} نتيجة من ملفات معلومات الجامعة المحلية.",
        "results": results,
    }


def format_university_info_answer(query: str) -> str:
    result = search_university_info(query)

    if not result.get("found"):
        return (
            "لم أجد جوابًا واضحًا داخل ملف معلومات الجامعة المحلي لهذا السؤال.\n\n"
            "تأكد أن ملف معلومات الجامعة موجود داخل مجلد `data` وأنه بصيغة JSON أو JSONL، "
            "أو أضف السؤال والجواب إلى ملف الأسئلة العامة."
        )

    rows = result.get("results", [])

    answer_parts = [
        "حسب ملف معلومات الجامعة المحلي، وجدت المعلومات التالية:\n"
    ]

    for i, row in enumerate(rows, 1):
        source = row.get("_source_file", "ملف محلي")

        # Prefer Q/A style if available.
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

        if question or answer:
            if question:
                answer_parts.append(f"**{i}. {question}**")
            else:
                answer_parts.append(f"**{i}. معلومة من {source}**")

            if answer:
                answer_parts.append(str(answer))
            else:
                clean_row = {
                    k: v for k, v in row.items()
                    if not k.startswith("_") and v not in (None, "", [])
                }
                answer_parts.append(json.dumps(clean_row, ensure_ascii=False, indent=2))
        else:
            clean_row = {
                k: v for k, v in row.items()
                if not k.startswith("_") and v not in (None, "", [])
            }
            answer_parts.append(f"**{i}. معلومة من {source}**")
            answer_parts.append(json.dumps(clean_row, ensure_ascii=False, indent=2))

        answer_parts.append(f"_المصدر المحلي: {source}_\n")

    return "\n".join(answer_parts).strip()
