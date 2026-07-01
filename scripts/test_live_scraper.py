from getpass import getpass
from pathlib import Path
import json

from tools.live_registration_scraper import scrape_student_available_courses
from tools.session_file_store import (
    get_available_courses_path,
    get_portal_status_path,
    get_live_courses_payload,
)


def main():
    print("MEU Live Scraper Test")
    print("---------------------")
    print("This test will open the portal once and save data to JSONL.")
    print("Password will not be printed or saved.")
    print()

    student_id = input("Student ID: ").strip()
    password = getpass("Password: ")

    session_id = "manual_test"

    result = scrape_student_available_courses(
        student_id=student_id,
        password=password,
        session_id=session_id,
        headless=True,
    )

    print()
    print("Scraper result:")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    print()
    print("Saved files:")
    print("Portal status:", get_portal_status_path(session_id))
    print("Available courses:", get_available_courses_path(session_id))

    print()
    print("Reading JSONL again:")
    payload = get_live_courses_payload(session_id)

    print("Status:", payload.get("status"))
    print("Message:", payload.get("message"))
    print("Courses count:", payload.get("courses_count", 0))

    courses = payload.get("courses", [])

    if courses:
        print()
        print("First 3 courses:")
        for course in courses[:3]:
            print(json.dumps(course, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
