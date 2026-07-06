"""
backend.py
==========
Backend for the Superior LMS Suite desktop app.

This module exposes an ``Api`` class whose public methods are invoked over a
local HTTP server (``server.py``) as ``POST /api/<method>``. It reuses the pure
helpers and scraping logic already implemented in ``main.py`` (imported as
``main``) so the original CLI keeps working untouched.

Long-running work (login / scrape) runs on its own background thread and returns
``{"started": True}`` immediately, so the UI never blocks. Progress and log
lines are buffered via ``_push`` and delivered to the frontend when it polls
``drain()`` (which maps events to the JS helpers ``pushLog`` / ``pushEvent`` /
``pushDone``).
"""

import os
import re
import sys
import json
import time
import random
import threading
import subprocess

import main  # the original CLI module — imported, never re-run (guarded by __main__)

import datetime

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException


# --------------------------------------------------------------------------- #
#  ERP (erp.superior.edu.pk) constants
# --------------------------------------------------------------------------- #
ERP_BASE = "https://erp.superior.edu.pk"
ERP_LOGIN_URL = f"{ERP_BASE}/web/login"
ERP_CLASSES_URL = f"{ERP_BASE}/faculty/classes"
ERP_CRED_FILE = "erp_credentials.txt"

# UI weightage key -> ERP assessment-type label (as shown on the ERP pages)
ERP_COMPONENTS = [
    ("final", "Final"),
    ("midterm", "Mid Term"),
    ("quiz", "Quiz"),
    ("assignment", "Assignment"),
    ("presentation", "Presentation"),
    ("project", "Project"),
    ("viva", "Viva"),
    ("classParticipation", "Class Participation"),
]
# Extra weightage rows that exist on the ERP table but not in our form — zero them.
ERP_EXTRA_ROWS = ["Performance Lab", "Poster Exhibition"]


def extract_clo(title: str):
    """Return the CLO number found in an activity title, or None.

    Matches 'CLO1', 'CLO 2', 'CLO-3', 'Final CLO 4', etc. (case-insensitive).
    """
    m = re.search(r"clo\s*[-_.# ]*0*(\d+)", title or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------- #
#  Log line classification + stdout capture
# --------------------------------------------------------------------------- #
def _classify(line: str) -> str:
    """Guess a log severity from a plain print() line so the UI can colour it."""
    low = line.lower()
    if any(k in low for k in ("failed", "error", "could not", "invalid",
                              "exception", "no such")):
        return "error"
    if any(k in low for k in ("no ", "skipping", "cancel", "warning", "not found")):
        return "warn"
    if any(k in low for k in ("downloaded", "saved", "successful", "complete",
                              "created", "found", "renamed")):
        return "success"
    return "info"


class _LogWriter:
    """A file-like object that forwards written lines to the UI log console.

    Installed temporarily as ``sys.stdout`` during a scrape so every existing
    ``print()`` in ``main.py`` streams straight into the app's log window.
    """

    def __init__(self, emit_raw, real_stream, forced_level=None):
        self._emit_raw = emit_raw
        self._real = real_stream
        self._forced = forced_level
        self._buf = ""

    def write(self, text):
        if self._real:
            try:
                self._real.write(text)
            except Exception:
                pass
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._flush_line(line)

    def _flush_line(self, line):
        if not line.strip():
            return
        level = self._forced or _classify(line)
        self._emit_raw(level, line.rstrip())

    def flush(self):
        if self._buf.strip():
            self._flush_line(self._buf)
            self._buf = ""


# --------------------------------------------------------------------------- #
#  Canonical folder names for the Rename tool (derived from main.build_report)
# --------------------------------------------------------------------------- #
RENAME_CANON = {
    "lab": [
        ("Attendance", ["attendance"]),
        ("Course Description", ["course description", "course discription",
                                "description", "course desc"]),
        ("Course Module", ["course module", "course modile", "module"]),
        ("Lab Manual", ["lab manual", "labmanual", "manual"]),
        ("Course Log", ["course log", "courselog"]),
        ("Final Paper", ["final paper", "final", "finals"]),
        ("Result", ["result", "results"]),
        ("Project", ["project", "projects"]),
        ("Lab Task", ["lab task", "labtask", "lab tasks"]),
    ],
    "theory": [
        ("Attendance", ["attendance"]),
        ("Course Log", ["course log", "courselog"]),
        ("Course Description", ["course description", "course discription",
                                "description", "course desc"]),
        ("Course Module", ["course module", "course modile", "module"]),
        ("Final", ["final", "final paper", "finals"]),
        ("Mids", ["mids", "midterm", "mid term"]),
        ("Quiz", ["quiz", "quizzes"]),
        ("Assignment", ["assignment", "assignments", "assigment", "assignent"]),
        ("Project", ["project", "projects"]),
        ("Result", ["result", "results"]),
    ],
}
# Folders that contain numbered sub-folders (1..4) to normalise as well.
NUMBERED = {"theory": ["Quiz", "Assignment"], "lab": []}


# --------------------------------------------------------------------------- #
#  The API surface exposed to JavaScript
# --------------------------------------------------------------------------- #
class Api:
    def __init__(self):
        self.driver = None        # live Selenium driver once signed in
        self.username = None
        self._cancel = False
        # thread-safe queue of {fn, payload} events polled by the UI via drain()
        self._events = []
        self._events_lock = threading.Lock()
        # ERP automation runs in its own separate Chrome window / session
        self.erp_driver = None
        self.erp_authed = False
        self._erp_cancel = False

    # ---- bridge helpers --------------------------------------------------- #
    def _push(self, fn_name, payload):
        with self._events_lock:
            self._events.append({"fn": fn_name, "payload": payload})

    def drain(self):
        """Return and clear buffered UI events. Polled by the frontend."""
        with self._events_lock:
            events, self._events = self._events, []
        return {"ok": True, "events": events}

    def _emit(self, level, message):
        self._push("pushLog", {"level": level, "message": str(message)})

    def _progress(self, current, total, label=""):
        self._push("pushEvent", {"type": "progress", "current": current,
                                 "total": total, "label": label})

    def _done(self, action, payload):
        """Signal the end of an async (threaded) operation back to the UI."""
        data = {"action": action}
        data.update(payload or {})
        self._push("pushDone", data)

    # ---- misc ------------------------------------------------------------- #
    def ping(self):
        return {"ok": True}

    def get_saved(self):
        saved = main.load_saved_credentials()
        if saved:
            return {"ok": True, "username": saved[0], "password": saved[1]}
        return {"ok": False}

    def pick_folder(self):
        """Open a native folder picker in a short-lived sub-process.

        Runs tkinter's askdirectory in its own process (its own main thread) to
        avoid Tcl thread-affinity problems when called from a server thread. The
        app re-invokes itself with ``--pick-folder`` so this works identically
        when running from source or from a packaged .exe.
        """
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--pick-folder"]
        else:
            app_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
            cmd = [sys.executable, app_py, "--pick-folder"]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=300)
            path = (proc.stdout or "").strip()
            if path and os.path.isdir(path):
                return {"ok": True, "path": path}
        except Exception as exc:
            self._emit("error", f"Folder dialog failed: {exc}")
        return {"ok": False}

    def open_path(self, path):
        """Open a folder in the OS file explorer."""
        try:
            if path and os.path.isdir(path):
                os.startfile(path)  # Windows
                return {"ok": True}
        except Exception as exc:
            self._emit("warn", f"Could not open folder: {exc}")
        return {"ok": False}

    # ---- authentication --------------------------------------------------- #
    def login(self, username, password, remember=True):
        """Kick off login on a background thread and return immediately.

        Launching Chrome via Selenium takes ~15s, so doing it inline would tie
        up the API bridge and make the window look "Not Responding". Progress is
        streamed via _emit and the final result via _done('login', …).
        """
        username = (username or "").strip()
        password = password or ""
        if not username or not password:
            return {"ok": False, "error": "Please enter both username and password."}

        def worker():
            self._emit("info", "Opening a secure browser window (first launch can take ~15s)…")
            try:
                self.driver = main.configure_driver(os.getcwd())
            except Exception as exc:
                self._emit("error", f"Failed to start browser: {exc}")
                self._done("login", {"ok": False, "error": f"Browser failed to start: {exc}"})
                return

            self._emit("info", f"Signing in as {username}…")
            try:
                ok = main.login(self.driver, username, password)
            except Exception as exc:
                self._emit("error", f"Login error: {exc}")
                self._quit_driver()
                self._done("login", {"ok": False, "error": str(exc)})
                return

            if not ok:
                self._emit("error", "Invalid username or password.")
                self._quit_driver()
                self._done("login", {"ok": False, "error": "Invalid username or password."})
                return

            if remember:
                try:
                    main.save_credentials(username, password)
                except Exception:
                    pass

            self.username = username
            name = main.get_display_name_from_username(username)
            self._emit("success", f"Signed in successfully. Welcome, {name}!")
            self._done("login", {"ok": True, "name": name, "username": username})

        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    def logout(self):
        self._quit_driver()
        self.username = None
        self._emit("info", "Signed out.")
        return {"ok": True}

    def is_authed(self):
        return {"ok": True, "authed": self.driver is not None,
                "username": self.username}

    def _quit_driver(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
        self.driver = None

    # ---- folder checker --------------------------------------------------- #
    def check_folder(self, root, course_type):
        if not root or not os.path.isdir(root):
            return {"ok": False, "error": "Please select a valid folder first."}
        course_type = "lab" if course_type == "lab" else "theory"

        report = main.build_folder_report(root, course_type)
        summary = main.format_folder_check_summary(report)
        try:
            main.save_folder_check_report(root, summary)
        except Exception:
            pass

        issues = (len(report["missing_folders"]) + len(report["missing_subfolders"])
                  + len(report["insufficient_files"]) + len(report["subfolder_issues"]))
        if issues == 0:
            self._emit("success", "Folder check passed — everything is in place.")
        else:
            self._emit("warn", f"Folder check finished — {issues} issue(s) found.")
        return {"ok": True, "report": report, "summary": summary, "issues": issues}

    def create_missing(self, root, course_type):
        if not root or not os.path.isdir(root):
            return {"ok": False, "error": "Please select a valid folder first."}
        course_type = "lab" if course_type == "lab" else "theory"
        report = main.build_folder_report(root, course_type)
        try:
            main.create_missing_folders(root, report)
            self._emit("success", "Missing folders & sub-folders created.")
        except Exception as exc:
            self._emit("error", f"Failed to create folders: {exc}")
            return {"ok": False, "error": str(exc)}
        return self.check_folder(root, course_type)

    # ---- folder rename ---------------------------------------------------- #
    def preview_renames(self, root, course_type):
        if not root or not os.path.isdir(root):
            return {"ok": False, "error": "Please select a valid folder first."}
        course_type = "lab" if course_type == "lab" else "theory"
        canon = RENAME_CANON.get(course_type, RENAME_CANON["theory"])
        canon_map = dict(canon)
        proposals = []

        for label, variations in canon:
            path = main.find_matching_directory(root, variations)
            if path and os.path.basename(path) != label:
                proposals.append({"path": path, "from": os.path.basename(path),
                                  "to": label, "parent": "(root)"})

        for label in NUMBERED.get(course_type, []):
            parent = main.find_matching_directory(root, canon_map.get(label, [label]))
            if not parent:
                continue
            base_variations = canon_map.get(label, [label])
            for i in range(1, 5):
                expected = []
                for v in base_variations:
                    expected += [f"{v} {i}", f"{v}{i}",
                                 f"{v}_{i}", f"{v} {i:02d}"]
                sub = main.find_matching_directory(parent, expected)
                target = f"{label} {i}"
                if sub and os.path.basename(sub) != target:
                    proposals.append({"path": sub, "from": os.path.basename(sub),
                                      "to": target, "parent": os.path.basename(parent)})

        if not proposals:
            self._emit("success", "Scan complete — all folder names already look correct.")
        else:
            self._emit("info", f"Scan complete — {len(proposals)} rename suggestion(s).")
        return {"ok": True, "proposals": proposals}

    def apply_renames(self, items):
        renamed = 0
        skipped = 0
        # Rename deepest paths first so a child (e.g. "assigment 1") is renamed
        # before its parent ("assigment"), keeping both paths valid in one pass.
        items = sorted(
            [it for it in (items or []) if it.get("path")],
            key=lambda it: it["path"].count(os.sep), reverse=True)
        for it in items:
            src = it.get("path")
            to = it.get("to")
            if not src or not to:
                skipped += 1
                continue
            dst = os.path.join(os.path.dirname(src), to)
            try:
                if not os.path.exists(src):
                    self._emit("warn", f"Skipped (no longer exists): {it.get('from')}")
                    skipped += 1
                    continue
                same = (os.path.normcase(os.path.abspath(src))
                        == os.path.normcase(os.path.abspath(dst)))
                if os.path.abspath(src) == os.path.abspath(dst):
                    continue
                if os.path.exists(dst) and not same:
                    self._emit("warn", f"Skipped (target already exists): {to}")
                    skipped += 1
                    continue
                if same:  # case-only change on Windows needs a two-step rename
                    tmp = os.path.join(os.path.dirname(src), to + "__tmp_rename__")
                    os.rename(src, tmp)
                    os.rename(tmp, dst)
                else:
                    os.rename(src, dst)
                self._emit("success", f"Renamed: {it.get('from')} → {to}")
                renamed += 1
            except Exception as exc:
                self._emit("error", f"Failed to rename {it.get('from')}: {exc}")
                skipped += 1
        self._emit("success", f"Rename finished — {renamed} renamed, {skipped} skipped.")
        return {"ok": True, "renamed": renamed, "skipped": skipped}

    # ---- scraper ---------------------------------------------------------- #
    def cancel_scrape(self):
        self._cancel = True
        self._emit("warn", "Cancel requested — finishing current step…")
        return {"ok": True}

    def start_scrape(self, options):
        if not self.driver:
            return {"ok": False, "error": "Please sign in first to use the scraper."}

        options = options or {}
        course_type = "lab" if options.get("courseType") == "lab" else "theory"
        download_root = options.get("downloadRoot")
        if not download_root or not os.path.isdir(download_root):
            return {"ok": False, "error": "Please select a valid download folder."}

        has_folder = bool(options.get("hasFolder"))
        rename_files = bool(options.get("renameFiles"))
        section_label = (options.get("section") or "").strip() or "UNKNOWN"
        session_label = (options.get("session") or "").strip() or "UNKNOWN"
        subject_label = (options.get("subject") or "").strip() or "UNKNOWN"
        department_label = (options.get("department") or "").strip() or "UNKNOWN"
        search_query = (options.get("searchQuery") or "").strip()
        scrape_choice = str(options.get("scrapeChoice") or "1")

        self._cancel = False

        def worker():
            real_out, real_err = sys.stdout, sys.stderr
            sys.stdout = _LogWriter(self._emit, real_out)
            sys.stderr = _LogWriter(self._emit, real_err, forced_level="error")
            try:
                result = self._run_scrape(
                    course_type, download_root, has_folder, rename_files,
                    section_label, session_label, subject_label, department_label,
                    search_query, scrape_choice,
                )
            except Exception as exc:
                self._emit("error", f"Scrape failed: {exc}")
                result = {"ok": False, "error": str(exc)}
            finally:
                sys.stdout, sys.stderr = real_out, real_err
            self._done("scrape", result)

        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    def _run_scrape(self, course_type, download_root, has_folder, rename_files,
                    section_label, session_label, subject_label, department_label,
                    search_query, scrape_choice):
        driver = self.driver

        if not has_folder:
            self._emit("info", f"Creating {course_type.title()} folder structure…")
            main.create_new_folder_structure(download_root, course_type)

        main.set_chrome_download_folder(driver, download_root)

        is_final = str(scrape_choice) == "final"
        if course_type == "theory":
            if is_final:
                mod_type, scrape_label = None, "Final"
            elif scrape_choice == "1":
                mod_type, scrape_label = "quiz", "Quiz"
            elif scrape_choice == "2":
                mod_type, scrape_label = "assign", "Assignment"
            else:
                mod_type, scrape_label = "quiz", "Mids"
        else:
            if is_final:
                mod_type, scrape_label = None, "Final"
            else:
                mod_type, scrape_label = "assign", "Task"

        self._emit("info", "Opening your course dashboard…")
        driver.get(main.MY_URL)

        course_link = None
        if search_query:
            self._emit("info", f"Searching for course '{search_query}'…")
            course_link = main.find_first_course_card(driver, search_query)
        if not course_link:
            cards = main.find_course_cards(driver)
            course_link = cards[0][0] if cards else None
        if not course_link:
            self._emit("error", "Could not find a matching course. Try a different search query.")
            return {"ok": False, "error": "Course not found."}

        driver.get(course_link)
        time.sleep(4)

        if is_final:
            return self._run_final_scrape(
                driver, download_root, rename_files,
                session_label, section_label, department_label, subject_label)

        activities = main.find_activity_pages(driver, mod_type)
        if not activities:
            self._emit("warn", f"No {scrape_label.lower()} activities found on the course page.")
            return {"ok": False, "error": f"No {scrape_label.lower()} activities found."}

        total = len(activities)
        self._emit("success", f"Found {total} {scrape_label.lower()}(s). Starting downloads…")
        self._progress(0, total, "Starting…")
        session = main.update_requests_session_from_driver(driver)

        for index, (assignment_url, assignment_title) in enumerate(activities, start=1):
            if self._cancel:
                self._emit("warn", "Scraping cancelled by user.")
                return {"ok": False, "cancelled": True}

            if scrape_label == "Mids":
                folder_name = "Mids"
                existing = main.find_matching_directory(
                    download_root, ["mids", "midterm", "mid term"])
            else:
                folder_name = f"{scrape_label} {index}"
                existing = main.find_matching_directory(download_root, [folder_name])
            task_folder = existing or os.path.join(download_root, folder_name)
            os.makedirs(task_folder, exist_ok=True)

            self._progress(index - 1, total, folder_name)
            print(f"Processing {folder_name}: {assignment_title}")
            self._scrape_activity(
                driver, session, assignment_url, task_folder, folder_name,
                index, mod_type, scrape_label, rename_files,
                session_label, section_label, department_label, subject_label)
            self._progress(index, total, folder_name)

        self._emit("success", "Scraping complete! Check your folder for the downloaded tasks.")
        self._progress(total, total, "Done")
        return {"ok": True, "total": total, "folder": download_root}

    def _scrape_activity(self, driver, session, activity_url, task_folder,
                         folder_name, index, activity_mod, scrape_label, rename_files,
                         session_label, section_label, department_label, subject_label):
        """Download one activity's question attachments + best/worst/average files.

        ``activity_mod`` is 'quiz' or 'assign' (a Moodle module type). Used by the
        normal loop (single mod type) and the Final loop (mixed, detected per URL).
        """
        driver.get(activity_url)
        time.sleep(3)

        attachment_links = main.get_links_to_download(driver)
        if not attachment_links:
            print(f"No download attachments found for {folder_name}.")
        else:
            for link_url, link_text in attachment_links:
                if self._cancel:
                    break
                ext = main.get_file_extension(link_url, link_text)
                if rename_files:
                    filename = main.format_download_filename(
                        session_label, section_label, department_label,
                        subject_label, index, link_text,
                        classification="Question", label=scrape_label)
                else:
                    filename = main.make_safe_filename(link_text) or f"{scrape_label}{index}-Question"
                    filename = f"{filename}-Question"
                save_path = os.path.join(task_folder, f"{filename}{ext}")
                main.download_file(session, link_url, save_path)

        if activity_mod == "quiz":
            main.process_quiz_results(
                driver, task_folder, folder_name, index,
                session_label, section_label, department_label, subject_label,
                rename_files, scrape_label)
            return

        try:
            grading_button = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, "a[href*='action=grading']")))
            grading_button.click()
            time.sleep(4)
        except TimeoutException:
            print(f"No grading page link found for {folder_name}. Skipping student downloads.")
            return

        student_file_links = main.get_links_to_download(driver)
        if not student_file_links:
            print(f"No student submission files found on grading page for {folder_name}.")
            return

        classifications = ["Worst", "Average", "Best"]
        if len(student_file_links) <= 3:
            selected_links = student_file_links
        else:
            selected_links = random.sample(student_file_links, 3)

        for classification, (file_url, link_text) in zip(classifications, selected_links):
            if self._cancel:
                break
            ext = main.get_file_extension(file_url, link_text)
            if rename_files:
                filename = main.format_download_filename(
                    session_label, section_label, department_label,
                    subject_label, index, link_text,
                    classification=classification, label=scrape_label)
            else:
                filename = main.make_safe_filename(link_text) or f"{scrape_label}{index}-{classification}"
                filename = f"{filename}-{classification}"
            save_path = os.path.join(task_folder, f"{filename}{ext}")
            main.download_file(session, file_url, save_path)

    def _run_final_scrape(self, driver, download_root, rename_files,
                          session_label, section_label, department_label, subject_label):
        """Scrape CLO-based finals into per-CLO folders inside the Final folder.

        Finds however many CLO activities exist on the course (e.g. only CLO2 and
        CLO3), creates one folder per CLO inside the Final / Final Paper folder,
        and scrapes each like a quiz/assignment.
        """
        final_root = main.find_matching_directory(
            download_root, ["final", "final paper", "final term", "finals"])
        if not final_root:
            final_root = os.path.join(download_root, "Final")
        os.makedirs(final_root, exist_ok=True)

        self._emit("info", "Scanning for CLO final activities…")
        seen = set()
        clo_activities = []
        for mt in ("quiz", "assign"):
            for url, title in main.find_activity_pages(driver, mt):
                clo = extract_clo(title)
                if clo is not None and clo not in seen:
                    seen.add(clo)
                    clo_activities.append((clo, mt, url, title))
        clo_activities.sort(key=lambda a: a[0])

        if not clo_activities:
            self._emit("warn", "No CLO final activities found on the course page.")
            return {"ok": False, "error": "No CLO final activities found."}

        total = len(clo_activities)
        labels = ", ".join(f"CLO{a[0]}" for a in clo_activities)
        self._emit("success", f"Found {total} CLO final(s): {labels}. Starting downloads…")
        self._progress(0, total, "Starting…")
        session = main.update_requests_session_from_driver(driver)

        for i, (clo, mt, url, title) in enumerate(clo_activities, start=1):
            if self._cancel:
                self._emit("warn", "Scraping cancelled by user.")
                return {"ok": False, "cancelled": True}
            folder_name = f"CLO{clo}"
            clo_folder = os.path.join(final_root, folder_name)
            os.makedirs(clo_folder, exist_ok=True)
            self._progress(i - 1, total, folder_name)
            print(f"Processing Final {folder_name}: {title}")
            self._scrape_activity(
                driver, session, url, clo_folder, folder_name, clo, mt, "CLO",
                rename_files, session_label, section_label, department_label, subject_label)
            self._progress(i, total, folder_name)

        self._emit("success", "Final scraping complete! Check the Final folder for CLO downloads.")
        self._progress(total, total, "Done")
        return {"ok": True, "total": total, "folder": final_root}

    # ===================================================================== #
    #  ERP AUTOMATION (erp.superior.edu.pk) — separate Chrome session
    # ===================================================================== #
    def _erp_quit(self):
        if self.erp_driver:
            try:
                self.erp_driver.quit()
            except Exception:
                pass
        self.erp_driver = None
        self.erp_authed = False

    def erp_get_saved(self):
        try:
            if os.path.exists(ERP_CRED_FILE):
                with open(ERP_CRED_FILE, "r", encoding="utf-8") as f:
                    lines = [ln.strip() for ln in f if ln.strip()]
                if len(lines) >= 2:
                    return {"ok": True, "username": lines[0], "password": lines[1]}
        except Exception:
            pass
        return {"ok": False}

    def _erp_save_credentials(self, username, password):
        try:
            with open(ERP_CRED_FILE, "w", encoding="utf-8") as f:
                f.write(f"{username}\n{password}\n")
        except Exception:
            pass

    def erp_is_authed(self):
        return {"ok": True, "authed": bool(self.erp_driver) and self.erp_authed}

    def erp_logout(self):
        self._erp_quit()
        self._emit("info", "Signed out of ERP.")
        return {"ok": True}

    def erp_cancel(self):
        self._erp_cancel = True
        self._emit("warn", "ERP: cancel requested — finishing current step…")
        return {"ok": True}

    def erp_login(self, username, password, remember=True):
        username = (username or "").strip()
        password = password or ""
        if not username or not password:
            return {"ok": False, "error": "Please enter both ERP Login ID and password."}

        def worker():
            self._emit("info", "Opening a separate ERP browser window…")
            try:
                self.erp_driver = main.configure_driver(os.getcwd())
            except Exception as exc:
                self._emit("error", f"Failed to start ERP browser: {exc}")
                self._done("erp_login", {"ok": False, "error": str(exc)})
                return
            d = self.erp_driver
            try:
                self._emit("info", f"Signing in to ERP as {username}…")
                d.get(ERP_LOGIN_URL)
                WebDriverWait(d, 25).until(
                    EC.presence_of_element_located((By.ID, "login")))
                d.find_element(By.ID, "login").clear()
                d.find_element(By.ID, "login").send_keys(username)
                d.find_element(By.ID, "password").clear()
                d.find_element(By.ID, "password").send_keys(password)
                d.find_element(By.CSS_SELECTOR, "button[type='submit']").click()

                deadline = time.time() + 25
                outcome = None
                while time.time() < deadline:
                    url = d.current_url
                    if "faculty" in url and "login" not in url:
                        outcome = "ok"
                        break
                    alerts = d.find_elements(By.CSS_SELECTOR, ".alert-danger")
                    if any("wrong" in (a.text or "").lower() for a in alerts):
                        outcome = "bad"
                        break
                    time.sleep(0.5)

                if outcome == "ok":
                    if remember:
                        self._erp_save_credentials(username, password)
                    self.erp_authed = True
                    self._emit("success", "ERP login successful.")
                    self._done("erp_login", {"ok": True, "username": username})
                elif outcome == "bad":
                    self._emit("error", "Wrong ERP login/password.")
                    self._erp_quit()
                    self._done("erp_login", {"ok": False, "error": "Wrong login/password."})
                else:
                    if "login" not in d.current_url:
                        self.erp_authed = True
                        if remember:
                            self._erp_save_credentials(username, password)
                        self._done("erp_login", {"ok": True, "username": username})
                    else:
                        self._emit("error", "ERP login timed out.")
                        self._erp_quit()
                        self._done("erp_login", {"ok": False, "error": "Login timed out."})
            except Exception as exc:
                self._emit("error", f"ERP login error: {exc}")
                self._erp_quit()
                self._done("erp_login", {"ok": False, "error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    # ---- fetch classes ---------------------------------------------------- #
    def erp_fetch_classes(self):
        if not self.erp_driver or not self.erp_authed:
            return {"ok": False, "error": "Please sign in to ERP first."}

        def worker():
            d = self.erp_driver
            try:
                self._emit("info", "Opening the ERP assessments page…")
                d.get(ERP_CLASSES_URL)
                WebDriverWait(d, 25).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
                time.sleep(3)

                # make sure a term is selected (default to the active term)
                self._erp_ensure_term(d)

                classes = self._erp_scrape_cards(d)
                if not classes:
                    self._emit("warn", "No classes found on the assessments page.")
                self._emit("success", f"Found {len(classes)} class(es).")
                self._done("erp_classes", {"ok": True, "classes": classes})
            except Exception as exc:
                self._emit("error", f"Failed to fetch classes: {exc}")
                self._done("erp_classes", {"ok": False, "error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    def _erp_ensure_term(self, d):
        try:
            sel = d.find_element(By.ID, "select_demo_1")
        except Exception:
            return
        try:
            select = Select(sel)
            current = ""
            try:
                current = select.first_selected_option.get_attribute("value") or ""
            except Exception:
                current = ""
            if current:
                return
            # find the active term option (its text contains "Active Term")
            target = None
            for opt in sel.find_elements(By.TAG_NAME, "option"):
                val = opt.get_attribute("value")
                if not val:
                    continue
                if "active term" in (opt.text or "").lower():
                    target = val
                    break
            if target:
                self._emit("info", "Selecting the active term…")
                select.select_by_value(target)
                time.sleep(3)
        except Exception:
            pass

    def _erp_scrape_cards(self, d):
        classes = []
        cards = d.find_elements(By.CSS_SELECTOR, ".md-card")
        for card in cards:
            try:
                name = card.find_element(
                    By.CSS_SELECTOR, ".heading_c .md-list-heading").text.strip()
            except Exception:
                continue
            if not name:
                continue
            subheading = ""
            try:
                sub_el = card.find_element(By.CSS_SELECTOR, ".sub-heading")
                subheading = (sub_el.text or "").strip()
                # drop badge text like "OBE Enabled" (may be same line or new line)
                for badge in sub_el.find_elements(By.CSS_SELECTOR, ".uk-badge"):
                    subheading = subheading.replace((badge.text or "").strip(), "")
                subheading = subheading.replace("\n", " ").strip()
            except Exception:
                pass

            configure_url = view_url = ""
            for a in card.find_elements(By.CSS_SELECTOR, "a[href]"):
                href = a.get_attribute("href") or ""
                if "/faculty/result/configure/" in href and not configure_url:
                    configure_url = href
                elif "/faculty/result/view/" in href and not view_url:
                    view_url = href

            cid = ""
            m = re.search(r"/id/(\d+)", configure_url or view_url or "")
            if m:
                cid = m.group(1)

            details = {}
            for b in card.find_elements(By.CSS_SELECTOR, "b.uk-text-small"):
                label = (b.text or "").replace(":", "").strip()
                try:
                    val = b.find_element(
                        By.XPATH, "following-sibling::span[1]").text.strip()
                except Exception:
                    val = ""
                if label and val:
                    details[label] = val

            classes.append({
                "id": cid,
                "name": name,
                "subheading": subheading,
                "classType": details.get("Class Type", ""),
                "department": details.get("Department", ""),
                "career": details.get("Career", ""),
                "configureUrl": configure_url,
                "viewUrl": view_url,
            })
        return classes

    # ---- create assessments ---------------------------------------------- #
    def erp_create_assessments(self, payload):
        if not self.erp_driver or not self.erp_authed:
            return {"ok": False, "error": "Please sign in to ERP first."}
        payload = payload or {}
        classes = payload.get("classes") or []
        if not classes:
            return {"ok": False, "error": "No classes selected."}

        self._erp_cancel = False

        def worker():
            d = self.erp_driver
            done = 0
            failed = 0
            total = len(classes)
            self._progress(0, total, "Starting…")
            for i, cfg in enumerate(classes, start=1):
                if self._erp_cancel:
                    self._emit("warn", "ERP automation cancelled.")
                    break
                name = cfg.get("name", f"Class {i}")
                self._emit("info", f"[{i}/{total}] Configuring: {name}")
                self._progress(i - 1, total, name)
                try:
                    self._erp_configure_weightage(d, cfg)
                    self._erp_create_component_assessments(d, cfg)
                    self._erp_set_visibility(d, cfg)
                    self._emit("success", f"[{i}/{total}] Done: {name}")
                    done += 1
                except Exception as exc:
                    self._emit("error", f"[{i}/{total}] Failed for {name}: {exc}")
                    failed += 1
                self._progress(i, total, name)

            self._emit("success" if not failed else "warn",
                       f"ERP assessments complete — {done} done, {failed} failed.")
            self._progress(total, total, "Done")
            self._done("erp_create", {"ok": failed == 0, "done": done, "failed": failed})

        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    def _erp_weightage_map(self, cfg):
        """Build {ERP label: weightage float} for all rows (0 for unspecified)."""
        w = cfg.get("weightages") or {}
        result = {}
        for key, label in ERP_COMPONENTS:
            try:
                result[label] = float(w.get(key) or 0)
            except (TypeError, ValueError):
                result[label] = 0.0
        for label in ERP_EXTRA_ROWS:
            result[label] = 0.0
        return result

    def _erp_configure_weightage(self, d, cfg):
        url = cfg.get("configureUrl")
        if not url:
            raise RuntimeError("missing configure URL")
        d.get(url)
        time.sleep(2.5)
        weights = self._erp_weightage_map(cfg)

        rows = d.find_elements(By.CSS_SELECTOR, "table tbody tr")
        for row in rows:
            cells = row.find_elements(By.CSS_SELECTOR, "td")
            if len(cells) < 2:
                continue
            row_label = (cells[0].text or "").strip()
            if row_label not in weights:
                continue
            value = weights[row_label]
            # reveal the editable field (pencil icon) then set the value
            try:
                pencil = row.find_element(
                    By.CSS_SELECTOR, "i.material-icons, i.md-icon")
                try:
                    pencil.click()
                except Exception:
                    d.execute_script("arguments[0].click();", pencil)
                time.sleep(0.4)
            except Exception:
                pass
            inp = None
            for candidate in row.find_elements(By.CSS_SELECTOR, "input"):
                itype = (candidate.get_attribute("type") or "").lower()
                if itype in ("hidden", "checkbox", "radio", "submit", "button"):
                    continue
                inp = candidate
                break
            if inp is None:
                continue
            try:
                inp.clear()
                inp.send_keys(str(value if value != int(value) else int(value)))
            except Exception:
                d.execute_script("arguments[0].value = arguments[1];", inp, str(value))
            time.sleep(0.2)

        # submit the weightage form
        try:
            btn = d.find_element(By.ID, "update_assessment_weightage_button")
            try:
                btn.click()
            except Exception:
                d.execute_script("arguments[0].click();", btn)
            time.sleep(3)
            self._emit("info", "Weightage updated.")
        except Exception:
            self._emit("warn", "Could not find the weightage Update button.")

    def _erp_create_component_assessments(self, d, cfg):
        """Create one assessment per component (splitting quiz/assignment)."""
        weights = cfg.get("weightages") or {}
        quiz_count = max(1, int(cfg.get("quizCount") or 1))
        assign_count = max(1, int(cfg.get("assignmentCount") or 1))
        today = datetime.date.today().strftime("%d-%m-%Y")

        # ensure we are on a page with the assessment-create form
        self._erp_goto_assessments(d, cfg)

        for key, label in ERP_COMPONENTS:
            try:
                weight = float(weights.get(key) or 0)
            except (TypeError, ValueError):
                weight = 0
            if weight <= 0:
                continue

            if key == "quiz":
                count = quiz_count
            elif key == "assignment":
                count = assign_count
            else:
                count = 1

            per_marks = round(weight / count, 2) if count else weight
            for n in range(1, count + 1):
                if self._erp_cancel:
                    return
                a_name = label if count == 1 else f"{label} {n}"
                self._erp_create_single_assessment(
                    d, cfg, label, a_name, weight, per_marks, today)

    def _erp_goto_assessments(self, d, cfg):
        # after weightage update the page usually lands on the assessments tab;
        # if the create dropdown isn't present, navigate to the view URL.
        if d.find_elements(By.ID, "select_demo_2"):
            return
        view_url = cfg.get("viewUrl")
        if view_url:
            d.get(view_url)
            time.sleep(2.5)

    def _erp_create_single_assessment(self, d, cfg, type_label, a_name,
                                      weight, max_marks, today):
        self._erp_goto_assessments(d, cfg)
        try:
            sel = d.find_element(By.ID, "select_demo_2")
        except Exception:
            self._emit("warn", f"Assessment dropdown not found for {a_name}.")
            return
        try:
            Select(sel).select_by_visible_text(type_label)
        except Exception:
            # match loosely by option text
            picked = False
            for opt in sel.find_elements(By.TAG_NAME, "option"):
                if type_label.lower() in (opt.text or "").lower():
                    opt.click()
                    picked = True
                    break
            if not picked:
                self._emit("warn", f"Assessment type '{type_label}' not available.")
                return
        time.sleep(1.5)

        def _set(name, value):
            for el in d.find_elements(By.CSS_SELECTOR, f"input[name='{name}']"):
                try:
                    el.clear()
                except Exception:
                    pass
                try:
                    el.send_keys(str(value))
                except Exception:
                    d.execute_script("arguments[0].value = arguments[1];", el, str(value))
                return True
            return False

        _set("ass_name", a_name)
        _set("ass_code", a_name)
        _set("weightage", weight if weight != int(weight) else int(weight))
        _set("max_marks", max_marks if max_marks != int(max_marks) else int(max_marks))
        # date field (best-effort — fill any empty date input with today)
        for el in d.find_elements(By.CSS_SELECTOR,
                                  "input[name*='date'], input[id*='date']"):
            try:
                if not (el.get_attribute("value") or "").strip():
                    d.execute_script("arguments[0].value = arguments[1];", el, today)
            except Exception:
                pass

        try:
            btn = d.find_element(By.ID, "create_assessment_button")
            try:
                btn.click()
            except Exception:
                d.execute_script("arguments[0].click();", btn)
            self._emit("success", f"Created assessment: {a_name}")
            time.sleep(3)
        except Exception:
            self._emit("warn", f"Could not click Create for {a_name}.")

    def _erp_set_visibility(self, d, cfg):
        """Toggle the student-visibility switch for each assessment (one per reload)."""
        visible = bool(cfg.get("studentVisible", True))
        self._erp_goto_assessments(d, cfg)
        # loop: find a switch whose state != desired, toggle it, wait for reload
        for _ in range(30):  # safety cap
            checkboxes = d.find_elements(By.CSS_SELECTOR, "input[id^='add_obe_']")
            target = None
            for cb in checkboxes:
                is_checked = cb.is_selected() or (cb.get_attribute("checked") is not None)
                if is_checked != visible:
                    target = cb
                    break
            if target is None:
                break
            try:
                d.execute_script("arguments[0].click();", target)
                time.sleep(2.5)  # onchange reloads the page
                self._erp_goto_assessments(d, cfg)
            except Exception:
                break
