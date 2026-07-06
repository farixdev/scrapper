import os
import re
import time
import random
import requests
import urllib.parse
from getpass import getpass
from pathlib import Path
from tkinter import Tk
import base64
from tkinter.filedialog import askdirectory
from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager

CREDENTIALS_FILE = "credentials.txt"
BASE_URL = "https://lms.superior.edu.pk"
LOGIN_URL = f"{BASE_URL}/local/mycustomlogin/index.php"
MY_URL = f"{BASE_URL}/my/"


def make_safe_filename(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|]+", "_", value)
    return value.strip().replace(" ", "_")

def get_display_name_from_username(username: str) -> str:
    local_part = username.split("@")[0]
    first_part = local_part.split(".")[0]
    return first_part.strip().capitalize()


def save_credentials(username: str, password: str) -> None:
    with open(CREDENTIALS_FILE, "w", encoding="utf-8") as out:
        out.write(f"{username}\n{password}\n")


def load_saved_credentials() -> tuple[str, str] | None:
    if not os.path.exists(CREDENTIALS_FILE):
        return None
    with open(CREDENTIALS_FILE, "r", encoding="utf-8") as inp:
        lines = [line.strip() for line in inp.readlines() if line.strip()]
    if len(lines) >= 2:
        return lines[0], lines[1]
    return None


def select_download_folder() -> str | None:
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    selected = askdirectory(title="Select folder to save downloads")
    root.destroy()
    return selected


def find_chromedriver_executable(installed_path: str) -> str:
    path = Path(installed_path)
    if path.is_file() and path.suffix.lower() == ".exe":
        return str(path)
    if path.is_dir():
        exe = next(path.rglob("chromedriver.exe"), None)
        if exe:
            return str(exe)
    parent = path.parent
    exe = next(parent.rglob("chromedriver.exe"), None)
    if exe:
        return str(exe)
    return str(path)


def configure_driver(download_dir: str) -> webdriver.Chrome:
    chrome_prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "profile.default_content_settings.popups": 0,
        "safebrowsing.enabled": True,
    }
    options = Options()
    options.add_experimental_option("prefs", chrome_prefs)
    options.add_argument("--start-maximized")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-extensions")
    options.add_argument("--log-level=3")
    options.add_argument("--disable-gcm-driver")
    options.add_experimental_option("excludeSwitches", ["enable-logging"])

    raw_path = ChromeDriverManager().install()
    executable_path = find_chromedriver_executable(raw_path)
    service = ChromeService(executable_path=executable_path, log_output=os.devnull)
    driver = webdriver.Chrome(service=service, options=options)
    return driver


def set_chrome_download_folder(driver: webdriver.Chrome, download_dir: str) -> None:
    
    try:
        driver.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": download_dir})
    except Exception:
        pass


def update_requests_session_from_driver(driver: webdriver.Chrome) -> requests.Session:
    session = requests.Session()
    for cookie in driver.get_cookies():
        session.cookies.set(cookie["name"], cookie["value"], domain=cookie.get("domain"))
    return session


def download_file(session: requests.Session, file_url: str, save_path: str) -> bool:
    try:
        response = session.get(file_url, stream=True, timeout=60)
        response.raise_for_status()
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        with open(save_path, "wb") as out:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    out.write(chunk)
        print(f"Downloaded: {save_path}")
        return True
    except Exception as exc:
        print(f"Failed to download {file_url}: {exc}")
        return False


def get_links_to_download(driver: webdriver.Chrome) -> list[tuple[str, str]]:
    links = []
    anchors = driver.find_elements(By.CSS_SELECTOR, "a[href*='pluginfile.php'], a[href$='.zip'], a[href$='.pdf'], a[href$='.doc'], a[href$='.docx'], a[href$='.xlsx'], a[href$='.ppt'], a[href$='.pptx']")
    for a in anchors:
        href = a.get_attribute("href")
        if not href:
            continue
        text = a.text.strip() or os.path.basename(urllib.parse.urlparse(href).path)
        links.append((href, text))
    return links


def get_file_extension(link_url: str, link_text: str) -> str:
    ext = os.path.splitext(link_text)[1]
    if ext:
        return ext
    parsed = urllib.parse.urlparse(link_url)
    ext = os.path.splitext(parsed.path)[1]
    if ext:
        return ext
    if ".zip" in link_url.lower():
        return ".zip"
    if ".pdf" in link_url.lower():
        return ".pdf"
    if ".doc" in link_url.lower():
        return ".doc"
    return ".dat"


def format_download_filename(session_label: str, section_label: str, department_label: str, subject_label: str, task_number: int, link_text: str = "", classification: str | None = None, label: str = "Task") -> str:
    base = f"{session_label}-{section_label}-{department_label}-{subject_label}-{label}{task_number}"
    if classification:
        return f"{base}-{classification}"
    if link_text:
        sanitized_link_text = make_safe_filename(link_text)
        if sanitized_link_text:
            return f"{base}-{sanitized_link_text}"
    return base


def create_course_folder_structure(root_dir: str, course_type: str) -> None:
    os.makedirs(root_dir, exist_ok=True)
    common_folders = [
        "Attendance",
        "Course Module",
        "Course Log",
        "Course Description",
        "Result",
        "Mid term",
        "Project",
    ]
    for folder_name in common_folders:
        os.makedirs(os.path.join(root_dir, folder_name), exist_ok=True)

    if course_type == "theory":
        os.makedirs(os.path.join(root_dir, "Final Term"), exist_ok=True)
        assignment_root = os.path.join(root_dir, "Assignment")
        quiz_root = os.path.join(root_dir, "Quiz")
        os.makedirs(assignment_root, exist_ok=True)
        os.makedirs(quiz_root, exist_ok=True)
        for index in range(1, 5):
            os.makedirs(os.path.join(assignment_root, f"Assignment {index}"), exist_ok=True)
            os.makedirs(os.path.join(quiz_root, f"Quiz {index}"), exist_ok=True)
    else:
        os.makedirs(os.path.join(root_dir, "Lab Manual"), exist_ok=True)
        os.makedirs(os.path.join(root_dir, "Lab Task"), exist_ok=True)
        os.makedirs(os.path.join(root_dir, "Final Paper"), exist_ok=True)


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def split_tokens(name: str) -> list[str]:
    return [token for token in re.split(r"[^a-z0-9]+", name.lower()) if token]


def match_name(candidate: str, expected_variations: list[str]) -> bool:
    candidate_tokens = split_tokens(candidate)
    for expected in expected_variations:
        expected_tokens = split_tokens(expected)
        if expected_tokens and all(token in candidate_tokens for token in expected_tokens):
            return True
    return False


def find_matching_directory(parent_dir: str, expected_variations: list[str]) -> str | None:
    try:
        for entry in os.scandir(parent_dir):
            if entry.is_dir() and match_name(entry.name, expected_variations):
                return entry.path
    except FileNotFoundError:
        return None
    return None

def list_files_in_directory(folder_path: str) -> list[str]:
    try:
        return sorted(entry.name for entry in os.scandir(folder_path) if entry.is_file())
    except FileNotFoundError:
        return []


def count_files_in_directory(folder_path: str) -> int:
    try:
        return sum(1 for entry in os.scandir(folder_path) if entry.is_file())
    except FileNotFoundError:
        return 0


def prompt_yes_no(prompt: str) -> bool:
    answer = input(prompt + " (y/n): ").strip().lower()
    return answer in ["y", "yes"]


def prompt_choice(prompt: str, choices: list[str]) -> str:
    while True:
        answer = input(prompt + " ").strip().lower()
        for choice in choices:
            if answer == choice.lower():
                return choice
        print(f"Please enter one of: {', '.join(choices)}")
        
def wait_for_url_contains(driver: webdriver.Chrome, text: str, timeout: int = 10) -> bool:
    try:
        WebDriverWait(driver, timeout).until(
            EC.url_contains(text)
        )
        return True
    except TimeoutException:
        return False


def build_folder_report(root_dir: str, course_type: str) -> dict:
    requirements = []
    if course_type == "lab":
        requirements = [
            ("Attendance", ["attendance"], 1),
            ("Course Description", ["course description", "course discription", "description", "course desc"], 1),
            ("Course Module", ["course module", "course modile", "module"], 1),
            ("Lab Manual", ["lab manual", "labmanual", "manual"], 1),
            ("Course Log", ["course log", "course log", "courselog"], 1),
            ("Final Paper", ["final paper", "final", "finals"], 5),
            ("Result", ["result", "results"], 3),
            ("Project", ["project", "projects"], 3),
            ("Lab Task", ["lab task", "labtask", "lab tasks"], "lab_task"),
        ]
    else:
        requirements = [
            ("Attendance", ["attendance"], 1),
            ("Course Log", ["course log", "courselog"], 1),
            ("Course Description", ["course description", "course discription", "description", "course desc"], 1),
            ("Course Module", ["course module", "course modile", "module"], 1),
            ("Final", ["final", "final paper", "finals"], 5),
            ("Mids", ["mids", "midterm", "mid term"], 5),
            ("Quiz", ["quiz", "quizzes"], {"type": "numbered_subfolders", "count": 4, "files_per_subfolder": 5}),
            ("Assignment", ["assignment", "assignments", "assigment", "assignent"], {"type": "numbered_subfolders", "count": 4, "files_per_subfolder": 5}),
            ("Project", ["project", "projects"], 3),
            ("Result", ["result", "results"], 3),
        ]

    report = {
        "root": os.path.abspath(root_dir),
        "course_type": course_type,
        "missing_folders": [],
        "insufficient_files": [],
        "missing_subfolders": [],
        "subfolder_issues": [],
        "simple_details": [],       # (label, folder_path, [file names])
        "lab_task_details": [],     # (task_folder_name, [file names])
        "numbered_details": [],     # (label, subfolder_name, [file names])
    }

    for label, variations, requirement in requirements:
        folder_path = find_matching_directory(root_dir, variations)
        if not folder_path:
            report["missing_folders"].append(label)
            continue

        if requirement == "lab_task":
            task_dirs = sorted(
                (entry for entry in os.scandir(folder_path) if entry.is_dir()),
                key=lambda e: e.name
            )
            if not task_dirs:
                report["missing_subfolders"].append("Lab Task subfolders")
            else:
                for task_entry in task_dirs:
                    files = list_files_in_directory(task_entry.path)
                    report["lab_task_details"].append((task_entry.name, files))
                    if len(files) < 5:
                        report["subfolder_issues"].append((task_entry.name, 5, len(files)))
            continue

        if isinstance(requirement, dict) and requirement.get("type") == "numbered_subfolders":
            sub_root = folder_path
            for index in range(1, requirement["count"] + 1):
                expected_names = [
                    f"{label} {index}",
                    f"{label}{index}",
                    f"{label}_{index}",
                    f"{label} {index:02d}",
                ]
                subfolder_path = find_matching_directory(sub_root, expected_names)
                if not subfolder_path:
                    report["missing_subfolders"].append(f"{label} {index}")
                    continue
                files = list_files_in_directory(subfolder_path)
                report["numbered_details"].append((label, f"{label} {index}", files))
                if len(files) < requirement["files_per_subfolder"]:
                    report["subfolder_issues"].append((f"{label} {index}", requirement["files_per_subfolder"], len(files)))
            continue

        files = list_files_in_directory(folder_path)
        report["simple_details"].append((label, folder_path, files))
        if len(files) < requirement:
            report["insufficient_files"].append((label, requirement, len(files)))

    return report


def format_folder_check_summary(report: dict) -> str:
    lines = []
    lines.append("=== Folder Check Report ===")
    lines.append(f"Location: {report['root']}")
    lines.append(f"Course Type: {report['course_type'].title()}")
    lines.append("")

    # ---- 1. EXISTING FILES DETAIL ----
    lines.append("---- Existing Folders & Files ----")

    if report["simple_details"]:
        for label, folder_path, files in report["simple_details"]:
            lines.append(f"\n[{label}]  ({len(files)} file(s))")
            if files:
                for f in files:
                    lines.append(f"   - {f}")
            else:
                lines.append("   (empty)")

    if report["lab_task_details"]:
        lines.append(f"\n[Lab Task]  ({len(report['lab_task_details'])} task folder(s) found)")
        for task_name, files in report["lab_task_details"]:
            lines.append(f"\n   {task_name}  ({len(files)} file(s))")
            if files:
                for f in files:
                    lines.append(f"      - {f}")
            else:
                lines.append("      (empty)")

    if report["numbered_details"]:
        grouped = {}
        for label, sub_name, files in report["numbered_details"]:
            grouped.setdefault(label, []).append((sub_name, files))
        for label, items in grouped.items():
            lines.append(f"\n[{label}]  ({len(items)} subfolder(s) found)")
            for sub_name, files in items:
                lines.append(f"\n   {sub_name}  ({len(files)} file(s))")
                if files:
                    for f in files:
                        lines.append(f"      - {f}")
                else:
                    lines.append("      (empty)")

    # ---- 2. MISSING / ISSUES ----
    lines.append("\n\n---- Missing / Issues ----")

    if report["missing_folders"]:
        lines.append("\nMissing folders:")
        for folder in report["missing_folders"]:
            lines.append(f"   - {folder}")

    if report["missing_subfolders"]:
        lines.append("\nMissing subfolders:")
        for folder in report["missing_subfolders"]:
            lines.append(f"   - {folder}")

    if report["insufficient_files"]:
        lines.append("\nFolders with too few files:")
        for label, expected, found in report["insufficient_files"]:
            lines.append(f"   - {label}: expected {expected}, found {found}")

    if report["subfolder_issues"]:
        lines.append("\nSubfolders with too few files:")
        for name, expected, found in report["subfolder_issues"]:
            lines.append(f"   - {name}: expected {expected}, found {found}")

    if not any(report[key] for key in ["missing_folders", "insufficient_files", "missing_subfolders", "subfolder_issues"]):
        lines.append("\nAll required folders and file counts are present.")

    return "\n".join(lines)


def save_folder_check_report(root_dir: str, summary: str) -> None:
    report_path = os.path.join(root_dir, "folder_check_report.txt")
    try:
        with open(report_path, "w", encoding="utf-8") as report_file:
            report_file.write(summary)
    except OSError:
        pass
    
def create_new_folder_structure(root_dir: str, course_type: str) -> None:
    os.makedirs(root_dir, exist_ok=True)
    first_pass = build_folder_report(root_dir, course_type)
    create_missing_folders(root_dir, first_pass)
    second_pass = build_folder_report(root_dir, course_type)
    create_missing_folders(root_dir, second_pass)


def create_missing_folders(root_dir: str, report: dict) -> None:
    if report["missing_folders"]:
        for folder_name in report["missing_folders"]:
            os.makedirs(os.path.join(root_dir, folder_name), exist_ok=True)
    if report["missing_subfolders"]:
        for missing in report["missing_subfolders"]:
            if missing.endswith(" subfolders"):
                parent_name = missing[: -len(" subfolders")]
                parent_folder = find_matching_directory(root_dir, [parent_name])
                if parent_folder:
                    os.makedirs(os.path.join(parent_folder, "Task 1"), exist_ok=True)
                else:
                    os.makedirs(os.path.join(root_dir, parent_name, "Task 1"), exist_ok=True)
                continue

            parent_name, _, _ = missing.partition(" ")
            parent_folder = find_matching_directory(root_dir, [parent_name])
            if parent_folder:
                os.makedirs(os.path.join(parent_folder, missing), exist_ok=True)
            else:
                os.makedirs(os.path.join(root_dir, missing), exist_ok=True)







def login(driver: webdriver.Chrome, username: str, password: str) -> bool:
    driver.get(LOGIN_URL)
    wait = WebDriverWait(driver, 20)
    wait.until(EC.presence_of_element_located((By.ID, "username")))
    driver.find_element(By.ID, "username").clear()
    driver.find_element(By.ID, "username").send_keys(username)
    driver.find_element(By.ID, "password").clear()
    driver.find_element(By.ID, "password").send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()
    if wait_for_url_contains(driver, "errorcode=3", timeout=8):
        return False
    if wait_for_url_contains(driver, "redirect=0", timeout=12) or wait_for_url_contains(driver, "/my/", timeout=12):
        return True
    return BASE_URL in driver.current_url and "errorcode" not in driver.current_url


def find_course_cards(driver: webdriver.Chrome) -> list[tuple[str, str]]:
    cards = driver.find_elements(By.CSS_SELECTOR, "[data-region='course-content'] a[href*='course/view.php'], a[href*='course/view.php']")
    results = []
    for card in cards:
        href = card.get_attribute("href")
        text = card.text.strip()
        if href:
            results.append((href, text))
    return results


def find_first_course_card(driver: webdriver.Chrome, query: str) -> str | None:
    try:
        wait = WebDriverWait(driver, 20)
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input[name='search']")))
        search_input = driver.find_element(By.CSS_SELECTOR, "input[name='search']")
        search_input.clear()
        search_input.send_keys(query)
        search_input.send_keys(Keys.RETURN)
        time.sleep(4)
    except (TimeoutException, NoSuchElementException):
        pass
    cards = find_course_cards(driver)
    if query:
        query_lower = query.lower()
        for href, text in cards:
            if query_lower in text.lower():
                return href
        for href, text in cards:
            if all(part in text.lower() for part in re.split(r"[-_ ]+", query_lower) if part):
                return href
    return cards[0][0] if cards else None


def find_activity_pages(driver: webdriver.Chrome, mod_type: str) -> list[tuple[str, str]]:
    activities = []
    elements = driver.find_elements(By.CSS_SELECTOR, ".activity-item[data-activityname] .activityname a, .activityname a.aalink")
    for a in elements:
        href = a.get_attribute("href")
        title = a.text.strip()
        if href and title and f"mod/{mod_type}/" in href:
            activities.append((href, title))
    return activities

def find_quiz_results_link(driver: webdriver.Chrome) -> str | None:
    try:
        results_el = driver.find_element(
            By.CSS_SELECTOR, "a.nav-link[href*='mod/quiz/report.php'][href*='mode=overview']"
        )
        return results_el.get_attribute("href")
    except NoSuchElementException:
        return None


def parse_quiz_grades_table(driver: webdriver.Chrome) -> list[tuple[float, str]]:
    """Returns list of (grade, review_attempt_url) for each finished attempt row."""
    results = []
    try:
        table = driver.find_element(By.CSS_SELECTOR, "table.generaltable, table#attempts")
    except NoSuchElementException:
        return results

    headers = table.find_elements(By.CSS_SELECTOR, "thead th")
    grade_col_index = None
    for i, th in enumerate(headers):
        if th.text.strip().startswith("Grade/"):
            grade_col_index = i
            break

    rows = table.find_elements(By.CSS_SELECTOR, "tbody tr")
    for row in rows:
        try:
            review_link = row.find_element(By.CSS_SELECTOR, "a.reviewlink, a[href*='review.php?attempt=']")
        except NoSuchElementException:
            continue
        review_url = review_link.get_attribute("href")

        grade_text = None
        cells = row.find_elements(By.CSS_SELECTOR, "td")
        if grade_col_index is not None and grade_col_index < len(cells):
            candidate = cells[grade_col_index].text.strip()
            if re.fullmatch(r"\d+(\.\d+)?", candidate):
                grade_text = candidate

        if not grade_text:
            for cell in cells:
                text = cell.text.strip()
                if re.fullmatch(r"\d+(\.\d+)?", text):
                    grade_text = text
                    break

        if grade_text:
            results.append((float(grade_text), review_url))

    return results


def get_quiz_average_grade(driver: webdriver.Chrome) -> float | None:
    try:
        avg_el = driver.find_element(By.CSS_SELECTOR, "span.average")
        return float(avg_el.text.strip())
    except (NoSuchElementException, ValueError):
        return None


def select_best_worst_average(grades: list[tuple[float, str]], average_grade: float | None) -> dict:
    if not grades:
        return {}
    best = max(grades, key=lambda g: g[0])
    worst = min(grades, key=lambda g: g[0])
    if average_grade is None:
        average_grade = sum(g[0] for g in grades) / len(grades)
    closest_to_average = min(grades, key=lambda g: abs(g[0] - average_grade))
    return {"Best": best, "Worst": worst, "Average": closest_to_average}


def save_current_page_as_pdf(driver: webdriver.Chrome, save_path: str) -> bool:
    try:
        result = driver.execute_cdp_cmd("Page.printToPDF", {
            "landscape": False,
            "printBackground": True,
        })
        pdf_data = base64.b64decode(result["data"])
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        with open(save_path, "wb") as out:
            out.write(pdf_data)
        print(f"Saved PDF: {save_path}")
        return True
    except Exception as exc:
        print(f"Failed to save PDF {save_path}: {exc}")
        return False


def process_quiz_results(
    driver: webdriver.Chrome,
    task_folder: str,
    folder_name: str,
    index: int,
    session_label: str,
    section_label: str,
    department_label: str,
    subject_label: str,
    rename_files: bool,
    scrape_label: str,
) -> None:
    results_link = find_quiz_results_link(driver)
    if not results_link:
        print(f"No Results link found for {folder_name}. Skipping student grade downloads.")
        return

    driver.get(results_link)
    time.sleep(3)

    grades = parse_quiz_grades_table(driver)
    if not grades:
        print(f"No attempt data found on Results page for {folder_name}.")
        return

    average_grade = get_quiz_average_grade(driver)
    selected = select_best_worst_average(grades, average_grade)

    for classification, (grade_value, review_url) in selected.items():
        driver.get(review_url)
        time.sleep(3)

        if rename_files:
            filename = format_download_filename(
                session_label, section_label, department_label, subject_label,
                index, "", classification=classification, label=scrape_label
            )
        else:
            filename = f"{scrape_label}{index}-{classification}"

        save_path = os.path.join(task_folder, f"{filename}.pdf")
        print(f"Saving {classification} attempt (grade: {grade_value}) for {folder_name}")
        save_current_page_as_pdf(driver, save_path)

        driver.get(results_link)
        time.sleep(2)


def build_file_name(session_label: str, section_label: str, department_label: str, subject_label: str, task_number: int, link_text: str, classification: str | None = None) -> str:
    base = f"{session_label}-{section_label}-{department_label}-{subject_label}-Task{task_number}"
    if classification:
        base = f"{base}-{classification}"
    sanitized_link_text = make_safe_filename(link_text)
    if sanitized_link_text:
        return f"{base}-{sanitized_link_text}"
    return base


def run():
    print("LMS Superior automation started.")
    saved = load_saved_credentials()
    if saved:
        use_saved = prompt_yes_no("Use saved credentials from credentials.txt?")
        if use_saved:
            username, password = saved
        else:
            username = input("Enter username: ").strip()
            password = getpass("Enter password: ")
            save_credentials(username, password)
    else:
        username = input("Enter username: ").strip()
        password = getpass("Enter password: ")
        save_credentials(username, password)

    action = prompt_choice("Choose option: 1 = Scrape data from LMS, 2 = Check folder", ["1", "2"])

    if action == "2":
        print("Folder check selected.")
        print("Please choose the folder location to check.")
        download_root = select_download_folder()
        if not download_root:
            print("No folder selected. Exiting.")
            return

        print(f"Selected folder: {download_root}")
        course_type = prompt_choice("Is this a Theory or Lab subject? (theory/lab):", ["theory", "lab"])
        report = build_folder_report(download_root, course_type)
        summary = format_folder_check_summary(report)
        print(summary)
        save_folder_check_report(download_root, summary)

        if report["missing_folders"] or report["missing_subfolders"]:
            if prompt_yes_no("Create missing folders only? (files will not be added)"):
                create_missing_folders(download_root, report)
                print("Missing folders/subfolders created. Re-run folder check if you want to verify again.")
        return

    print("Starting browser. Chrome will open now to verify credentials.")
    temp_dir = os.getcwd()
    driver = configure_driver(temp_dir)
    try:
        if not login(driver, username, password):
            print("Login failed. Please check your username and password.")
            return
        print("Login successful.")
        display_name = get_display_name_from_username(username)
        print(f"Hi {display_name}")

        has_folder = prompt_yes_no("Do you have the download folder already created?")

        choose = input("Press 'c' and Enter to select download location: ").strip().lower()
        if choose != "c":
            print("Selection cancelled. Exiting.")
            return

        download_root = select_download_folder()
        if not download_root:
            print("No folder selected. Exiting.")
            return

        print(f"Selected folder: {download_root}")
        if not prompt_yes_no("Proceed with this location?"):
            print("Operation cancelled.")
            return

        course_type = input("Is this a Theory or Lab subject? (theory/lab): ").strip().lower()
        if course_type not in ["theory", "lab"]:
            print("Please enter either 'theory' or 'lab'. Exiting.")
            return

        if not has_folder:
            print(f"Creating {course_type.title()} folder structure in the selected location...")
            create_new_folder_structure(download_root, course_type)
            print("Folder structure created.")

        set_chrome_download_folder(driver, download_root)

        rename_files = prompt_yes_no("Do you want to rename downloaded files using session/section/subject/department?")
        session_label = section_label = subject_label = department_label = ""
        if rename_files:
            section_label = input("Enter section short form (example SE, DB, F26, 6C): ").strip() or "UNKNOWN"
            session_label = input("Enter session short form: ").strip() or "UNKNOWN"
            subject_label = input("Enter subject short form: ").strip() or "UNKNOWN"
            department_label = input("Enter department short form: ").strip() or "UNKNOWN"
            action = input("Choose action: 1 = Download all tasks: ").strip()
            if action != "1":
                print("No supported action selected. Exiting.")
                return

        
        driver.get(MY_URL)
        course_link = None
        while not course_link:
            search_query = input("Enter course search query in DEPARTMENT-SECTION form (example AI-4C): ").strip()
            if search_query:
                course_link = find_first_course_card(driver, search_query)
            else:
                cards = find_course_cards(driver)
                course_link = cards[0][0] if cards else None

            if not course_link:
                print("Could not find a matching course card. Please try a different search query.")
                driver.get(MY_URL)

        driver.get(course_link)
        time.sleep(4)

        if course_type == "theory":
            scrape_choice = prompt_choice("Choose what to scrape: 1 = Quiz, 2 = Assignment, 3 = Mid", ["1", "2", "3"])
            if scrape_choice == "1":
                mod_type = "quiz"
                scrape_label = "Quiz"
            elif scrape_choice == "2":
                mod_type = "assign"
                scrape_label = "Assignment"
            else:
                mod_type = "quiz"
                scrape_label = "Mids"
        else:
            mod_type = "assign"
            scrape_label = "Task"

        activities = find_activity_pages(driver, mod_type)
        if not activities:
            print(f"No {scrape_label.lower()} activities found on the course page.")
            return

        print(f"Found {len(activities)} {scrape_label.lower()}(s). Proceeding...")
        session = update_requests_session_from_driver(driver)

        for index, (assignment_url, assignment_title) in enumerate(activities, start=1):
            if scrape_label == "Mids":
                folder_name = "Mids"
                existing_folder = find_matching_directory(download_root, ["mids", "midterm", "mid term"])
            else:
                folder_name = f"{scrape_label} {index}"
                existing_folder = find_matching_directory(download_root, [folder_name])
            task_folder = existing_folder or os.path.join(download_root, folder_name)
            os.makedirs(task_folder, exist_ok=True)
            print(f"Processing {folder_name}: {assignment_title}")
            driver.get(assignment_url)
            time.sleep(3)

            attachment_links = get_links_to_download(driver)
            if not attachment_links:
                print(f"No download attachments found for {folder_name}.")
            else:
                for link_url, link_text in attachment_links:
                    ext = get_file_extension(link_url, link_text)
                    if rename_files:
                        filename = format_download_filename(session_label, section_label, department_label, subject_label, index, link_text, classification="Question", label=scrape_label)
                    else:
                        filename = make_safe_filename(link_text) or f"{scrape_label}{index}-Question"
                        filename = f"{filename}-Question"
                    save_path = os.path.join(task_folder, f"{filename}{ext}")
                    download_file(session, link_url, save_path)

            if mod_type == "quiz":
                process_quiz_results(
                    driver, task_folder, folder_name, index,
                    session_label, section_label, department_label, subject_label,
                    rename_files, scrape_label,
                )
                continue

            try:
                grading_button = WebDriverWait(driver, 10).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, "a[href*='action=grading']"))
                )
                grading_button.click()
                time.sleep(4)
            except TimeoutException:
                print(f"No grading page link found for {folder_name}. Skipping student downloads.")
                continue

            student_file_links = get_links_to_download(driver)
            if not student_file_links:
                print(f"No student submission files found on grading page for {folder_name}.")
                continue

            classifications = ["Worst", "Average", "Best"]
            if len(student_file_links) <= 3:
                selected_links = student_file_links
            else:
                selected_links = random.sample(student_file_links, 3)

            for classification, (file_url, link_text) in zip(classifications, selected_links):
                ext = get_file_extension(file_url, link_text)
                if rename_files:
                    filename = format_download_filename(session_label, section_label, department_label, subject_label, index, link_text, classification=classification, label=scrape_label)
                else:
                    filename = make_safe_filename(link_text) or f"{scrape_label}{index}-{classification}"
                    filename = f"{filename}-{classification}"
                save_path = os.path.join(task_folder, f"{filename}{ext}")
                download_file(session, file_url, save_path)


        print("Automation complete. Check the selected folder for downloaded tasks.")
    finally:
        driver.quit()


if __name__ == "__main__":
    run()
