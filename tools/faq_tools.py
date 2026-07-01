from tools.jsonl_loader import load_jsonl


FAQ_FILE = "data/faq.jsonl"


def search_faq(question: str) -> dict:
    """
    Search FAQ from JSONL.
    Simple keyword matching for MVP.
    """
    rows = load_jsonl(FAQ_FILE)
    q = (question or "").strip().lower()

    best = None
    best_score = 0

    for row in rows:
        stored_question = str(row.get("question", "")).lower()
        answer = str(row.get("answer", ""))

        score = 0
        for word in q.split():
            if word and word in stored_question:
                score += 1

        if score > best_score:
            best = row
            best_score = score

    if best and best_score > 0:
        return {
            "found": True,
            "question": best.get("question"),
            "answer": best.get("answer"),
        }

    return {
        "found": False,
        "message": "هذا السؤال غير موجود حاليًا في ملف الأسئلة الشائعة.",
    }
