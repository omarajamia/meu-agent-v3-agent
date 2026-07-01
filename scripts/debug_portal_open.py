import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

LOGIN_URL = "https://reg.meu.edu.jo/faces/ui/login.xhtml"

async def main():
    debug_dir = Path("runtime_sessions/debug")
    debug_dir.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        print("Opening:", LOGIN_URL)

        try:
            response = await page.goto(
                LOGIN_URL,
                wait_until="domcontentloaded",
                timeout=120000
            )

            print("Opened URL:", page.url)
            print("Response status:", response.status if response else "No response")
            print("Title:", await page.title())

            await page.screenshot(
                path=str(debug_dir / "login_page.png"),
                full_page=True
            )

            html = await page.content()
            (debug_dir / "login_page.html").write_text(html, encoding="utf-8")

            inputs = await page.locator("input").evaluate_all("""
                els => els.map(e => ({
                    type: e.type,
                    name: e.name,
                    id: e.id,
                    placeholder: e.placeholder
                }))
            """)

            buttons = await page.locator("button, input[type='submit'], a").evaluate_all("""
                els => els.slice(0, 40).map(e => ({
                    tag: e.tagName,
                    type: e.type || "",
                    text: e.innerText || e.value || "",
                    name: e.name || "",
                    id: e.id || ""
                }))
            """)

            print("\nInputs:")
            print(json.dumps(inputs, ensure_ascii=False, indent=2))

            print("\nButtons / Links:")
            print(json.dumps(buttons, ensure_ascii=False, indent=2))

            print("\nSaved screenshot:")
            print(debug_dir / "login_page.png")

            print("\nSaved HTML:")
            print(debug_dir / "login_page.html")

        except Exception as e:
            print("ERROR:", repr(e))

        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
