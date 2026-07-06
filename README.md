# Superior LMS Suite

A polished **white & purple desktop app** that automates repetitive Superior University
tasks — scraping course material from the LMS, keeping submission folders tidy, and
setting up assessments on the ERP. Built for faculty who are tired of doing it by hand.

The interface runs in a clean, frameless **app window** (powered by your system's Edge
or Chrome — no tabs, no address bar) and drives a real Chrome session behind the scenes
for the automation.

---

## Features

| Tool | What it does |
|------|--------------|
| **Course Scraper** | Logs into the LMS and downloads quizzes / assignments / mid-terms (theory) or lab tasks (lab) into tidy folders. Includes a **Final** mode that finds CLO-based finals and files each CLO into its own folder. Optional smart file renaming. Live progress ring. |
| **Folder Checker** | Verifies every required folder and file count exists for a course type, and one-click creates anything missing. |
| **Folder Rename** | Scans a course folder and renames messy sub-folders to their correct standard names (preview → select → apply). |
| **ERP Automation** | Signs into the Superior ERP (separate window), reads your class cards, and — from a weightage form with a live 100 % validator — auto-configures assessment weightages and creates the assessments (splitting quizzes/assignments into numbered items). |

Every action streams into a built-in **Activity Log** console, with loaders, toast
notifications and confirmation dialogs throughout.

---

## Requirements

- **Windows 10 / 11**
- **Microsoft Edge** or **Google Chrome** — for the app window (Edge ships with Windows).
- **Google Chrome** — required for the LMS/ERP automation (Selenium drives Chrome). The
  matching driver is downloaded automatically on first use.
- A **Superior LMS** account (for scraping) and/or **ERP** account (for ERP automation).
  The folder tools work fully offline.

If you're running the packaged **.exe**, you do **not** need Python installed.

---

## Run the packaged app (for end users)

1. Unzip the `SuperiorLMSSuite` folder anywhere.
2. Double-click **`SuperiorLMSSuite.exe`**.
3. An app window opens. Sign in (or click *"Continue without signing in"* to use just the
   folder tools). Close the window to quit.

> The first time you scrape/automate, a Chrome window opens and the browser driver
> downloads — this can take 10–20 seconds. That's normal.

---

## Run from source (for developers)

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

- `python serve.py` — start only the local server and open the printed URL in any browser
  (handy for development / if no Edge or Chrome app window is available).
- `python main.py` — the original command-line scraper still works, unchanged.

## Build the shareable app yourself

```bash
build.bat
```

This installs PyInstaller and produces `dist\SuperiorLMSSuite\`. Zip that folder to share
it — the recipient does not need Python or any of the dependencies.

---

## Architecture

| File | Purpose |
|------|---------|
| `app.py` | Entry point: starts the local server, opens the Edge/Chrome app window, and serves the native folder picker (`--pick-folder`). |
| `server.py` | Local HTTP server (localhost only): serves `web/` and routes `POST /api/*` to the backend, `GET/POST /api/drain` for streamed log/progress events. |
| `backend.py` | The `Api` class — LMS scraping, folder checking/renaming, and ERP automation. Wraps the logic in `main.py`. |
| `main.py` | Original LMS scraping logic + CLI (unchanged). |
| `web/` | `index.html`, `styles.css`, `app.js` — the UI. |
| `build.bat` | Packages the app into a distributable folder via PyInstaller. |

The UI never freezes: long jobs (login, scrape, ERP) run on background threads and stream
status back to the interface, which polls `/api/drain`.

---

## Privacy & credentials

- Saved logins are stored **locally only** in `credentials.txt` / `erp_credentials.txt`
  and are **git-ignored** — they are never committed or uploaded anywhere.
- Nothing is sent to any server except the Superior LMS/ERP sites you log into.
- The local server binds to `127.0.0.1` (your machine only).

---

## Notes

- Signing in opens a Chrome window (Selenium) that stays open and is reused for the run.
- **Folder Checker** and **Folder Rename** need no login.
- The **ERP Automation** page interactions were built to match Superior's current ERP; if
  the ERP layout changes, the on-page steps may need small selector updates.
