# CriticalMaking2027: notes for Claude

- **Two outputs from one source.**
  - GitHub Pages (Jekyll; `index.md`, `exercises/`, `welcome.md`).
  - Canvas, via `canvas/deploy.py`.
  - Read `README.md` and `canvas/README.md` before changing either.
- **Canvas-only material.** The interview videos, their captions and the reading PDFs live only in the gitignored `canvas/media/`. Never commit them, link them from the site, or embed videos in site pages.
- **No lecture or demo videos.** Exercise pages must be self-sufficient written guidance; the only videos in the course are the guest interviews, and they are only in Canvas.
- **Dates live in two places.**
  - Each exercise's `canvas:` front matter (machine-read).
  - The prose in `index.md`: schedule headers, Contents anchor slugs, grading table.
  - Keep them in sync. Schedule headers must start `### Week <Number>: …`, because the layout's quilt-block script, the CSS and the deployer's readings extraction depend on it. The site has no remote theme; all styling is in `_layouts/default.html` and `assets/css/style.scss` (plain CSS: avoid Sass `min()`/`max()`).
- **Quinn Daedal.** Always use this name for the Week Nine guest. Their former name must not appear anywhere: content, captions, file names or commit messages.
- **Canvas sign-in.** There is no API token. A live deploy opens a Chrome/Edge window for the instructor to sign in (`canvas/browser_login.py`), then works on that session's cookies plus Canvas's CSRF header (`canvas/canvas_client.py`). The session is held in the running program's memory only (`canvas/canvas_session.py`) and must not be written to disk by default. Only `CANVAS_STAY_SIGNED_IN=yes` in `canvas/.env` saves it, to `canvas/.session.json`, which is gitignored and as secret as a password: never commit it, print it or copy it elsewhere.
- **Update Canvas page.** `canvas/gui.py` (page: `canvas/gui.html`; launcher: `canvas/update-canvas.bat`) is a local web page over the same deployer: it runs `deploy.main()` in-process and never talks to Canvas itself. `canvas/changes.py` records what each live deploy sent in the gitignored `canvas/.deployed.json` and compares the files against it. Anything new that the deployer sends must be added to the snapshot in `changes.py`, or the page will not notice it changing. `canvas/.gui.json` (gitignored) holds the running page's launch key.
- **Course Courier.** `course-courier/` is a separate, general tool (its own README, guide, sample course, tests and `.gitignore`) waiting to move to its own repository. It must stay self-contained: nothing in it may import from, or name, `canvas/` or this course, and this course's deployer does not use it. It holds the Canvas sign-in in memory only, too; its opt-in is the page's **Stay signed in** box. It is excluded from the Jekyll site in `_config.yml`. Its tests: `python -m pytest` from inside `course-courier/`.
- **Deploy order.** Dry run first. Once a course is published, every redeploy needs `--publish`, or pages revert to unpublished. Modules whose start date has passed are frozen unless `--force`.
- **Tests.** Run `.venv\Scripts\python -m pytest canvas`. Some open the local Chrome/Edge headless against a fake Canvas (`-m "not real_browser"` leaves them out). Media tools use a separate `.venv-media`.
