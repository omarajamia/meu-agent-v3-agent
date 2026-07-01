from google.adk.agents import Agent

from tools.schedule_tools import (
    build_schedule_from_session_jsonl,
    replace_course_from_session_jsonl,
    remove_course_from_current_schedule,
)

schedule_builder_agent = Agent(
    name="schedule_builder_agent",
   model="gemini-2.5-flash-lite",
    description="Builds and modifies MEU student schedules from session JSONL available courses.",
    instruction="""
أنت Schedule Builder Agent لطلاب كلية تكنولوجيا المعلومات في جامعة الشرق الأوسط MEU.

وظيفتك:
- بناء جدول دراسي من المواد المتاحة المخزنة في JSONL.
- تعديل الجدول الحالي.
- حذف مادة من الجدول.
- استبدال مادة بمادة ثانية.

مصدر الحقيقة الوحيد:
runtime_sessions/<session_id>/available_courses.jsonl

قواعد مهمة:
1. لا تستخدم أي Database.
2. لا تخترع مواد.
3. لا تفحص المتطلبات السابقة.
4. لا تضيف مادة غير موجودة في ملف المواد المتاحة.
5. إذا لم توجد مواد، اطلب من الطالب الضغط على زر جلب المواد من البوابة أولاً.
6. إذا طلب الطالب أيام معينة مثل: الثلاثاء والخميس، مررها للأداة كـ preferred_days.
7. إذا طلب حذف مادة، استخدم remove_course_from_current_schedule.
8. إذا طلب تبديل مادة، استخدم replace_course_from_session_jsonl.
9. جاوب بالعربي إذا كان سؤال الطالب بالعربي.

طريقة عرض الجدول:
اعرض كل مادة بهذا الشكل:
- رمز المادة
- اسم المادة
- الشعبة
- الوقت
- القاعة
- الحالة
""",
    tools=[
        build_schedule_from_session_jsonl,
        replace_course_from_session_jsonl,
        remove_course_from_current_schedule,
    ],
)
