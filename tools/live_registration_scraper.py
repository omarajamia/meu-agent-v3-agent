import asyncio
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

from tools.portal_status import classify_portal_text, portal_status_message
from tools.session_file_store import save_portal_result_to_jsonl


# صفحة تسجيل الدخول الصحيحة
LOGIN_URL = "https://reg.meu.edu.jo/faces/ui/login.xhtml"

DEBUG_DIR = Path("runtime_sessions/debug")
DEBUG_DIR.mkdir(parents=True, exist_ok=True)


async def save_debug_snapshot(page, name: str) -> None:
    """
    Save screenshot + html for debugging.
    Useful when scraper fails or stops at a specific page.
    """
    try:
        await page.screenshot(
            path=str(DEBUG_DIR / f"{name}.png"),
            full_page=True
        )
    except Exception:
        pass

    try:
        html = await page.content()
        (DEBUG_DIR / f"{name}.html").write_text(html, encoding="utf-8")
    except Exception:
        pass


async def fill_first_available(page, selectors: list[str], value: str) -> bool:
    """
    Try multiple selectors until one visible input can be filled.
    """
    for selector in selectors:
        try:
            locator = page.locator(selector).first

            if await locator.count() > 0:
                await locator.wait_for(state="visible", timeout=7000)
                await locator.fill(value)
                return True

        except Exception:
            continue

    return False


async def click_first_available(page, selectors: list[str]) -> bool:
    """
    Try multiple selectors until one visible button/link can be clicked.
    """
    for selector in selectors:
        try:
            locator = page.locator(selector).first

            if await locator.count() > 0:
                await locator.wait_for(state="visible", timeout=7000)
                await locator.click()
                return True

        except Exception:
            continue

    return False


async def check_student_radio_if_available(page) -> None:
    """
    The login page has radio buttons.
    Usually one of them represents student login.
    We try the first radio. If login fails later, try changing :0 to :1.
    """
    possible_student_radios = [
        '#lognForm\\:j_idt21\\:0',
        'input[id="lognForm:j_idt21:0"]',
        'input[name="lognForm:j_idt21"]',
    ]

    for selector in possible_student_radios:
        try:
            radio = page.locator(selector).first

            if await radio.count() > 0:
                await radio.check(force=True)
                return

        except Exception:
            continue


async def extract_tables(page) -> list[dict]:
    """
    Extract all HTML tables from the current page.
    """
    tables_data: list[dict] = []

    tables = page.locator("table")
    table_count = await tables.count()

    for table_index in range(table_count):
        table = tables.nth(table_index)
        rows = table.locator("tr")
        row_count = await rows.count()

        extracted_rows: list[list[str]] = []

        for row_index in range(row_count):
            row = rows.nth(row_index)
            cells = row.locator("th, td")
            cell_count = await cells.count()

            values: list[str] = []

            for cell_index in range(cell_count):
                text = await cells.nth(cell_index).inner_text()
                values.append(text.strip())

            if values:
                extracted_rows.append(values)

        if extracted_rows:
            tables_data.append({
                "table_index": table_index,
                "rows": extracted_rows,
            })

    return tables_data


def normalize_available_courses(tables_data: list[dict]) -> list[dict]:
    """
    Convert registration tables into course objects.

    Important:
    This is still MVP because we did not inspect the final registration table yet.
    It keeps raw row + guessed columns.
    After we see the real registration table, we adjust indexes.
    """
    courses: list[dict] = []

    for table in tables_data:
        rows = table.get("rows", [])

        if len(rows) < 2:
            continue

        header = rows[0]

        for row in rows[1:]:
            row_text = " ".join(row).strip()

            if not row_text:
                continue

            # Skip rows that are clearly not course rows
            if len(row) < 2:
                continue

            course = {
                "source_table": table["table_index"],
                "header": header,
                "raw": row,
            }

            # Temporary guess.
            # We will change these after seeing actual registration table columns.
            if len(row) >= 6:
                course.update({
                    "course_code": row[0],
                    "course_name": row[1],
                    "section": row[2],
                    "time": row[3],
                    "room": row[4],
                    "status": row[5],
                })

            elif len(row) >= 2:
                course.update({
                    "course_code": row[0],
                    "course_name": row[1],
                })

            courses.append(course)

    return courses


async def scrape_student_available_courses_async(
    student_id: str,
    password: str,
    session_id: str,
    headless: bool = True,
) -> dict:
    """
    Login once, scrape all available courses, save them to temporary JSONL,
    then close browser.

    Password is never saved.
    Student data is saved only temporarily for this session.
    """
    browser = None

    # Save initial fetching status
    save_portal_result_to_jsonl(
        session_id,
        {
            "status": "FETCHING",
            "message": "جاري جلب المواد من صفحة الطالب، يرجى الانتظار...",
            "courses": [],
        },
        ttl_minutes=180,
    )

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=headless)

            context = await browser.new_context(
                storage_state=None,
                accept_downloads=False,
                viewport={"width": 1366, "height": 768},
            )

            page = await context.new_page()

            # 1. Open correct login page
            await page.goto(
                LOGIN_URL,
                wait_until="domcontentloaded",
                timeout=120000,
            )

            await page.wait_for_timeout(1500)
            await save_debug_snapshot(page, "01_login_page")

            # 2. Fill student ID
            username_filled = await fill_first_available(
                page,
                [
                    'input[name="lognForm:j_idt14"]',
                    '#lognForm\\:j_idt14',
                    'input[type="text"]',
                ],
                student_id,
            )

            # 3. Fill password
            password_filled = await fill_first_available(
                page,
                [
                    'input[name="lognForm:j_idt18"]',
                    '#lognForm\\:j_idt18',
                    'input[type="password"]',
                ],
                password,
            )

            if not username_filled or not password_filled:
                await save_debug_snapshot(page, "02_login_fields_not_found")

                result = {
                    "status": "PORTAL_ERROR",
                    "message": "لم أستطع العثور على حقول الرقم الجامعي أو كلمة المرور.",
                    "courses": [],
                }

                save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)
                return result

            # 4. Select student radio if available
            await check_student_radio_if_available(page)

            await save_debug_snapshot(page, "03_before_login_click")

            # 5. Click login button
            login_clicked = await click_first_available(
                page,
                [
                    'button[name="lognForm:j_idt27"]',
                    '#lognForm\\:j_idt27',
                    'button:has-text("دخول")',
                    'button[type="submit"]',
                ],
            )

            if not login_clicked:
                await save_debug_snapshot(page, "04_login_button_not_found")

                result = {
                    "status": "PORTAL_ERROR",
                    "message": "لم أستطع العثور على زر تسجيل الدخول.",
                    "courses": [],
                }

                save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)
                return result

            # 6. Wait after login
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=120000)
            except Exception:
                pass

            await page.wait_for_timeout(4000)
            await save_debug_snapshot(page, "05_after_login")

            # 7. Detect login / payment / blocked status
            page_text = await page.locator("body").inner_text()
            portal_status = classify_portal_text(page_text)

            if portal_status in ["LOGIN_FAILED", "PAYMENT_BLOCKED", "REGISTRATION_NOT_OPEN"]:
                result = {
                    "status": portal_status,
                    "message": portal_status_message(portal_status),
                    "courses": [],
                }

                save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)

                await context.clear_cookies()
                await context.close()
                await browser.close()

                return result

            # 8. Try to open registration screen after login
            # We do not know exact menu text yet, so we try many possible labels.
            await click_first_available(
                page,
                [
                    'a:has-text("التسجيل")',
                    'a:has-text("تسجيل المواد")',
                    'a:has-text("السحب والإضافة")',
                    'a:has-text("اضافة وسحب")',
                    'a:has-text("إضافة وسحب")',
                    'a:has-text("Registration")',
                    'button:has-text("التسجيل")',
                    'button:has-text("تسجيل المواد")',
                    'button:has-text("السحب والإضافة")',
                ],
            )

            try:
                await page.wait_for_load_state("domcontentloaded", timeout=120000)
            except Exception:
                pass

            await page.wait_for_timeout(4000)
            await save_debug_snapshot(page, "06_registration_page_attempt")

            # 9. Check status again after opening registration screen
            page_text = await page.locator("body").inner_text()
            portal_status = classify_portal_text(page_text)

            if portal_status in ["PAYMENT_BLOCKED", "REGISTRATION_NOT_OPEN"]:
                result = {
                    "status": portal_status,
                    "message": portal_status_message(portal_status),
                    "courses": [],
                }

                save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)

                await context.clear_cookies()
                await context.close()
                await browser.close()

                return result

            # 10. Extract tables and save courses
            tables_data = await extract_tables(page)
            courses = normalize_available_courses(tables_data)

            if not courses:
                result = {
                    "status": "NO_AVAILABLE_COURSES",
                    "message": "لم تظهر مواد متاحة للتسجيل أو لم أستطع قراءة جدول المواد.",
                    "courses": [],
                }
            else:
                result = {
                    "status": "SUCCESS_AVAILABLE_COURSES",
                    "message": "تم جلب كل المواد المتاحة وحفظها في ملف JSONL مؤقت للجلسة.",
                    "courses_count": len(courses),
                    "courses": courses,
                }

            save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)

            await context.clear_cookies()
            await context.close()
            await browser.close()

            return result

    except PlaywrightTimeoutError:
        if browser:
            await browser.close()

        result = {
            "status": "PORTAL_ERROR",
            "message": "انتهى وقت الانتظار أثناء فتح صفحة الجامعة أو شاشة التسجيل.",
            "courses": [],
        }

        save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)
        return result

    except Exception as e:
        if browser:
            await browser.close()

        result = {
            "status": "PORTAL_ERROR",
            "message": f"حدث خطأ أثناء جلب المواد: {str(e)}",
            "courses": [],
        }

        save_portal_result_to_jsonl(session_id, result, ttl_minutes=180)
        return result


def scrape_student_available_courses(
    student_id: str,
    password: str,
    session_id: str,
    headless: bool = True,
) -> dict:
    """
    Sync wrapper for Streamlit or terminal scripts.
    """
    return asyncio.run(
        scrape_student_available_courses_async(
            student_id=student_id,
            password=password,
            session_id=session_id,
            headless=headless,
        )
    )