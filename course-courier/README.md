# Course Courier

*~\*~ Your course files, flown to Canvas by carrier pigeon ~\*~*

Write a Canvas course as a folder of plain text files. Course Courier shows
you, module by module, what has changed since Canvas last saw it, and sends
one module, just what changed, or the entire course. It can also turn a
course that is already in Canvas into such a folder.

No API token: you sign in to Canvas in an ordinary browser window, and the
tool works as you while it is running. The sign-in is held in memory only
and written nowhere, unless you tick **Stay signed in**.

## Start

| On… | Do this |
| --- | --- |
| Windows | Double-click `start.bat` |
| a Mac | Double-click `start.command` |
| Linux, or any terminal | `./start.sh` |

You need **Python 3.11+** and **Chrome or Edge**. The first start sets
itself up (a minute or two); after that the page opens straight away, with a
sample course, *BASK 101: Underwater Basket Weaving*, ready to poke.

**Read [GUIDE.md](GUIDE.md)** for the tour. It is also on the page itself,
under *The Guide*.

## What is in this folder

| | |
| --- | --- |
| `GUIDE.md` | The friendly guide: start here. |
| `FORMAT.md` | Every setting a course folder can have. |
| `sample-course/` | A pretend course, with notes in every file. |
| `courses/` | Where imported and new courses are put (not committed). |
| `start.bat`, `start.command`, `start.sh` | Double-click to run. |
| `courier/` | The tool. |
| `tests/` | Its tests, and the pretend Canvas they run against. |

Inside `courier/`:

| File | What it does |
| --- | --- |
| `gui.py`, `gui.html`, `doc.html` | The page, and the small local server behind it. |
| `course.py` | Reads a course folder. |
| `render.py` | Markdown to the HTML Canvas wants; follows links between files. |
| `plan.py` | Works out exactly what would be sent, part by part. |
| `changes.py` | Compares that with what was last sent. |
| `deploy.py` | Sends it. |
| `files.py` | Uploads files, once each. |
| `imscc.py`, `html2md.py` | Turns a Canvas export into a course folder. |
| `browser_login.py`, `canvas_session.py`, `canvas_client.py` | Signing in, and talking to Canvas. |
| `store.py`, `workspace.py`, `fileio.py` | What is remembered, and where. |
| `__main__.py` | The command line (`python -m courier --help`). |

## How it treats your Canvas course

- It **never deletes**. (The one exception: a line you take out of a
  module's list is taken out of the module, if this tool put it there. The
  page or assignment itself stays.)
- It **leaves alone anything students can already see**, unless you ask for
  that module by name.
- **Draft never hides**: sending as Draft adds new things unpublished and
  leaves published things published.
- It does not read or touch quizzes, announcements, groups, external tools
  or grades.

## Where things stand

This is new. Everything it does is exercised by its tests against a pretend
Canvas (`tests/mock_canvas.py`), which is only as good as its author's
understanding of the real one. **Try it on a sandbox course before a live
one**, and expect to find something the pretend Canvas got wrong.

## Working on the tool

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest                        # everything
.venv/bin/python -m pytest -m "not real_browser"  # skip the tests that open Chrome
```

The tests marked `real_browser` drive a real Chrome or Edge, headless,
against the pretend Canvas's sign-in page. Set `CANVAS_BROWSER` to the
browser's path if it is not found.

Nothing in the tests touches the network or a real course.

## Private files

Never commit, share or print:

- `.session.json`: your Canvas session, as good as a password while it lasts.
  It exists only while **Stay signed in** is ticked (it is off unless you
  turn it on); otherwise the sign-in is never written to disk.
- `.courier/` inside a course folder: the tool's notes on what it has sent.

Both are in `.gitignore`.

## Moving this to its own repository

The folder is self-contained: copy it out and `git init`. It carries its own
`.gitignore` and `.gitattributes`. Before publishing it, choose a licence:
there is none here yet.
