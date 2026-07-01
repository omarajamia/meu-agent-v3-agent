def classify_portal_text(page_text: str) -> str:
    """
    Classify student portal state from visible page text.
    This function is intentionally keyword-based to keep the first MVP simple.
    """
    text = (page_text or "").strip().lower()

    login_failed_keywords = [
        "اسم المستخدم أو كلمة المرور غير صحيحة",
        "كلمة المرور غير صحيحة",
        "invalid username",
        "invalid password",
        "login failed",
    ]

    payment_keywords = [
        "ذمم",
        "مالي",
        "المالية",
        "رسوم",
        "مستحقات",
        "غير مسموح",
        "payment",
        "financial",
        "blocked",
        "fees",
    ]

    registration_closed_keywords = [
        "التسجيل غير متاح",
        "شاشة التسجيل غير مفتوحة",
        "لا يمكنك التسجيل",
        "فترة التسجيل",
        "registration is not available",
        "registration closed",
        "registration not open",
    ]

    for word in login_failed_keywords:
        if word in text:
            return "LOGIN_FAILED"

    for word in payment_keywords:
        if word in text:
            return "PAYMENT_BLOCKED"

    for word in registration_closed_keywords:
        if word in text:
            return "REGISTRATION_NOT_OPEN"

    return "UNKNOWN"


def portal_status_message(status: str) -> str:
    messages = {
        "LOGIN_FAILED": "بيانات الدخول غير صحيحة.",
        "PAYMENT_BLOCKED": "يبدو أن هناك مانع مالي أو ذمم تمنع فتح شاشة التسجيل.",
        "REGISTRATION_NOT_OPEN": "شاشة التسجيل غير متاحة حاليًا لهذا الطالب.",
        "NO_AVAILABLE_COURSES": "لم تظهر مواد متاحة للتسجيل حاليًا.",
        "SUCCESS_AVAILABLE_COURSES": "تم جلب المواد المتاحة للتسجيل.",
        "PORTAL_ERROR": "حدث خطأ أثناء قراءة صفحة الطالب.",
        "UNKNOWN": "لم أستطع تحديد حالة صفحة التسجيل بوضوح.",
    }

    return messages.get(status, "حالة غير معروفة.")
