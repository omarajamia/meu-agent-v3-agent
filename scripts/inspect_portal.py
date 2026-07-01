"""
Use this script only with your own test account or authorized test account.
It helps inspect the student portal columns after login.

Run:
python scripts/inspect_portal.py
"""
import asyncio
from getpass import getpass
from playwright.async_api import async_playwright


LOGIN_URL = "https://reg.meu.edu.jo/"


async def main():
    student_id = input("Student ID: ").strip()
    password = getpass("Password: ")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        page = await browser.new_page()
        await page.goto(LOGIN_URL, wait_until="domcontentloaded")

        print("Opened portal. Inspect manually, then close browser.")
        await page.wait_for_timeout(120000)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
