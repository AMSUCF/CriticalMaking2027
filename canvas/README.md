# Canvas Deployer

Deploys ENG 6819 Critical Making in Digital Humanities (Spring 2027) to Canvas
(Webcourses) from this repository. The public Jekyll site
(<https://anastasiasalter.net/CriticalMaking2027>) stays the source of truth
for the syllabus (`index.md`) and the exercise pages (`exercises/*.md`); the
deployer turns them into Canvas modules, pages, graded discussions and
assignments, and adds the Canvas-only material — interview videos and reading
PDFs — that is never committed or put on the public site.

Adapted from the HumanitiesAI deployer: same upsert-by-id/title design, same
freeze rules, same dry-run previews. It has **no access token**: it signs in
through a browser window, the way CanvasCourseBackup does (see
[Signing in](#signing-in)).

There are two ways to run it: the **[Update Canvas page](#the-update-canvas-page)**,
which shows what has changed since the last update and sends it with a
button, and the command line (`deploy.py`), which the page runs for you.

## Setup

From the **repository root**:

```
python -m venv .venv
.venv\Scripts\pip install -r canvas/requirements.txt
copy canvas\.env.example canvas\.env
```

(`.venv-media`, if present, belongs to the media tools in `canvas/tools/`;
the deployer only uses `.venv`.)

Edit `canvas/.env`:

```
CANVAS_URL=https://webcourses.ucf.edu
CANVAS_COURSE_ID=000000
```

`CANVAS_COURSE_ID` is the number in the course URL. Neither value is a
secret. (An optional third line, `CANVAS_STAY_SIGNED_IN=yes`, keeps you
signed in between runs: see [Signing in](#signing-in). Without it, nothing
about your sign-in is written to disk.) A `.env` from before the change still works (it calls the address
`CANVAS_API_URL`); delete its `CANVAS_API_TOKEN` line, which nothing reads,
and delete the token itself in Webcourses (**Account → Settings → Approved
Integrations**) if it is still listed there.

Run everything **from `canvas/`**:

```
cd canvas
..\.venv\Scripts\python deploy.py --all --dry-run
```

## The Update Canvas page

Double-click **`canvas\update-canvas.bat`**, or from `canvas/` run:

```
..\.venv\Scripts\python gui.py
```

A console window stays open (that is the program) and a page opens in your
browser. Keep the console open while you use the page; **Close Update
Canvas** at the foot of the page, or Ctrl+C in the console, ends it.
Starting it a second time reopens the page that is already running.

### What it shows

The page reads the course files, compares them with what was last sent to
Canvas, and says what to do at the top:

| The page says | Meaning | The suggested button |
| --- | --- | --- |
| **Canvas is up to date.** | Nothing has changed since the last update. | none |
| **Only Week Five: Map has changed.** | One part differs. | **Update Week Five: Map** |
| **4 parts of the course have changed.** | A few differ; they are listed. | **Update these 4** |
| **The whole course needs updating.** | Every week not yet open to students differs: usually a change to something shared (the rubric, the page band), or going from Draft to Published. | **Update the entire course** |
| **Nothing has gone to Canvas yet.** | A new course shell. | **Send the entire course** |
| **There is no record yet of what Canvas has.** | The course was deployed before this page existed (see [The first time](#the-first-time)). | **Update the entire course** |
| **Nothing to send, but changes are waiting.** | The only changes are in weeks already open to students (below). | none |
| **Up to date, apart from 1 part that can't be read.** | A file has a slip in it (its row says which file and roughly where). Everything else is compared as usual, and an update of the entire course leaves that part out. | none |

**Update the entire course** is always there as the second button, and an
update can always be run again: every write replaces what is there. **Check
again** re-reads the files; so does coming back to the page from your editor.

Below that, every week, break module, the Syllabus page and the course image
has a row with one of:

- **Up to date**: what was last sent is what the files say now.
- **Changed**: with the parts that differ and the file each comes from
  (for example *Overview page · exercises/four_maps.md* or *Dates and
  points*). **See changes** shows the wording that changed (the old struck
  through, the new highlighted), the dates and points that moved, the files
  that were added or replaced, and the page as Canvas will show it.
- **Not in Canvas yet**: never sent.
- **No record yet**: in Canvas, but sent before the record was kept.
- **Can't be read**: the file has a problem (the row says what); fix it and
  come back to the page.

A row that needs sending has its own **Update** button, so any one week can
go by itself. A row that is up to date can still be sent again from **Look
inside**.

What counts as a change is *what the deployer would send*, so the page
follows a change to wherever it lands. A new reading under Week Three in
`index.md` marks Week Three (its Readings + Interview page) and the Syllabus
page; a rubric edit in `course.yml` marks every exercise that uses the
rubric; a re-exported video marks its week's Files.

### Draft or Published

The switch under the buttons is the deployer's `--publish`: **Draft** sends
everything unpublished, **Published** sends it visible to students. Turn a
Draft course to Published and every part shows as *Not published yet*,
because each one has to be sent again to be published.

The other direction is never suggested. Once any part has gone out
Published, the page starts on Published, and a part that is published in
Canvas is not shown as changed just because the switch says Draft. Sending a
published part as Draft would hide it from students; the page warns before
doing that, and sending one week as a Draft does not turn the rest of the
course into one.

### Weeks already open to students

A week that has opened is marked **Open to students** and is left alone:
**Update the entire course** passes over it, and its changes are listed as
waiting. To send a deliberate fix, use that row's **Update anyway…** (or tick
*Also update the weeks already open* when updating the entire course). That
is the deployer's `--force`.

### While it runs

Pressing an update button shows what will be sent and asks you to confirm.
If Canvas wants a sign-in, the page says so and a browser window opens for
it ([Signing in](#signing-in)). Then the page shows each module as it goes,
with the deployer's full output under *Everything the deployer said*.
**Stop** ends the run before the next module: what has gone to Canvas stays
there and is on record, so the page then shows exactly what is left.

If a run dies in the middle of a week (the connection drops, Canvas refuses
something), that week is marked **The last update did not finish** until it
is sent again: some of it reached Canvas and some did not, and the page does
not guess which.

### The first time

In a course that was deployed before this page existed, every row says **No
record yet**. Either **Update the entire course** once, which starts the
record, or, if you know Canvas already has what the files say, choose
**Canvas already matches my files**: that records the files as they are now
without sending anything. Only the second depends on your word: a week that
did differ would be shown as up to date until its file next changes.

### What it cannot see

The record is of what *was sent*, not of what Canvas holds now. An edit made
by hand in Canvas (or by a co-instructor) is invisible to the page, and the
next update of that week replaces it. The deployer's rules for what it keeps
still apply: a hand-embedded interview video survives
([below](#hand-uploading-an-interview-fallback)).

The deployer never deletes. Take a part out of the files (the welcome page,
a week's readings, its discussion prompt) and the page lists it as **No
longer sent**: it stays in Canvas as it was until you remove it there.

### What it keeps and who can reach it

- `canvas/.deployed.json` (gitignored) is the record: for each part, what
  the last live deploy sent, when, and whether as Draft or Published. Every
  live deploy writes it, from the page or the command line; a dry run does
  not. It is tied to the course in `.env`, so a record from another course
  shell counts for nothing. Deleting it loses nothing in Canvas: the page
  goes back to **No record yet**.
- `canvas/.gui.json` (gitignored) exists while the page is running and holds
  its address and launch key. It is deleted on closing.
- The page is served to this computer only (`127.0.0.1`), on a port chosen at
  start-up, and answers only to the address it opened, which carries a key
  made for that launch. The Canvas session stays in the program, in memory
  (see [Signing in](#signing-in)): the page is told the name you are signed
  in as, nothing else.
- The page's fonts come from Google Fonts, as the course site's do; without a
  connection it falls back to the system's.

`gui.py --no-browser` prints the address instead of opening it; `--port N`
fixes the port.

## Signing in

Canvas access tokens are being retired, so the deployer doesn't use one. A
live run (anything without `--dry-run`) signs in like this:

1. It opens Chrome or Edge at the Webcourses sign-in page, in a new,
   temporary profile, so your usual browser isn't touched. Sign in there the
   way you always do (NID, multi-factor). Nothing is typed or clicked for
   you, and your password never passes through the deployer.
2. When Canvas shows you as signed in, the deployer reads that window's
   Canvas cookies through the browser's DevTools interface (the one
   Playwright uses), closes the window and deletes the profile. It takes
   only the Canvas site's own cookies: not the sign-in pages', and not any
   set for all of `ucf.edu`. While the window is open, that interface
   listens on this computer only (`127.0.0.1`).
3. Every request then carries those cookies and, for anything that changes
   the course, the CSRF header Canvas requires: what Canvas's own pages
   send. The cookies only ever go to the Canvas site, never to the
   file-storage host during uploads.

**The sign-in is not saved.** The session is held in the running program's
memory and written nowhere:

- The **Update Canvas page** asks you to sign in once each time you start
  it. It stays signed in, for as many updates as you like, until you **Shut
  down** (or press **Sign out**).
- A **`deploy.py` command** is its own short run of the program, so each
  live one opens the sign-in window: in the usual order of dry run → deploy
  → review → `--publish`, that is twice (a dry run never signs in).

When Canvas itself ends the session, the next run opens the window again; if
that happens in the middle of a run, the window opens then, and the run
carries on afterwards.

**To stay signed in between runs**, on a computer that is yours alone, add
this line to `canvas/.env`:

```
CANVAS_STAY_SIGNED_IN=yes
```

The session is then also kept in `canvas/.session.json`, and later runs pick
it up until Canvas ends it. **That file is a signed-in session: whoever holds
it is you, in Canvas, until it ends.** It is gitignored. Never commit it or
share it. Take the line out again and the next run deletes the file.

- `deploy.py --sign-in` on its own signs in and prints the course name: a
  quick check of the address, the course id and your access. With `--all` or
  `--week` it forces a fresh sign-in first.
- `deploy.py --sign-out` signs out of Canvas and deletes the saved session,
  if there is one. Canvas treats it as it does its own Logout button, so
  expect to be signed out in your browser too.

You need Chrome, Edge or Brave. If yours isn't found, set `CANVAS_BROWSER` to
the path of its program file.

## Flags

| Flag | Effect |
| --- | --- |
| `--all` | Every stem in `weeks` + `extra`, the break modules, the Syllabus page, the course image, and (with Week One) the Welcome page and Activity Verification. |
| `--week NAME` | One week: a full stem (`exercises/one_selfie`) or its last part (`one_selfie`). Repeat it for several weeks. |
| `--syllabus` | The Syllabus page. |
| `--breaks` | The break modules. |
| `--course-image` | The course image. |
| `--dry-run` | No Canvas calls and no sign-in. Writes `preview/*.html` (`one_selfie.html`, `one_selfie-readings.html`, `one_selfie-discussion.html`, `reflection-assignment.html`, `welcome.html`, `syllabus.html`) and prints a one-line summary per module. Missing media is reported; uploaded-file ids show as `FILE-<name>`. |
| `--publish` | Create/update everything as **published** (default: unpublished). |
| `--force` | Also redeploy modules (and Activity Verification, and break modules) that have already opened. Without it, live content is frozen (below). |
| `--simple-syllabus` | Write `preview/simple_syllabus.html`: `index.md` split into `## ` sections for pasting into Simple Syllabus. |
| `--sign-in` | Sign in through a new browser window even if a session is still good. Alone: sign in, name the course, deploy nothing. |
| `--sign-out` | Sign out of Canvas (everywhere) and delete `.session.json`, if `CANVAS_STAY_SIGNED_IN` made one. |

`--week`, `--syllabus`, `--breaks` and `--course-image` combine, which is how
the Update Canvas page sends "these four parts" in one run:
`deploy.py --week two_comic --week six_game --syllabus --publish`.

## What gets deployed

For each stem, a module (unlocks at 00:00 ET on `week_start`) containing, in
order:

1. *(first week only)* the page **Welcome! (Read this first!)** from
   `welcome.md` at the repo root (skipped with a warning if missing);
2. **"{Week X}: Readings + Interview"** — a Canvas-only page with
   `## Readings` (that week's bullets from `index.md`), **Reading PDFs**
   (links to the uploaded PDFs) and **Featured Interview: {guest}** (the
   uploaded video, or a placeholder). Only for stems in `weeks`, and skipped
   when a week has no readings, PDFs, or interview;
3. the exercise page, titled `"Overview: " + title` (front matter `title`) so it is
   not confused with the discussion or assignment that carries the bare title;
4. the graded discussion — or, for `type: assignment`, an assignment taking a
   URL or upload — with the Making Exercise rubric if `rubric: true`;
5. *(the `activity_verification.module_of` stem only)* the Activity
   Verification assignment (text entry).

Week One (the first stem in `weeks`) and the `extra` stems (the final
reflection) go in the **Course Requirements** assignment group, with Activity
Verification; every other week goes in **Making Exercises**.

A **break** module (e.g. Week Ten: Spring Break) has an unlock date and a
single text header, and sits after the stem named in `after`. Changing its
`text` rewords that header in place.

Module positions follow course order (`weeks` + `extra`, breaks inserted), so
deployed modules take positions 1..N; put any hand-made modules after them.
`--all` (or `--syllabus`) also writes a **Syllabus** page (not in a module)
from `index.md`.

Due dates are 23:59 America/New_York; unlocks 00:00. Discussions lock one
week after the due date unless `close:` or `hard_close:` says otherwise.

## Exercise front matter

Each `exercises/*.md` file listed in `course.yml` needs a `canvas:` block:

```yaml
---
title: "Making Exercise One: Selfie"
canvas:
  module: "Week Two: Selfie"          # module name; week label = text before ':' ("Week Two")
  week_start: 2027-01-18
  due: 2027-01-24
  points: 7
  discussion: true                     # default true; false = no graded item
  discussion_title: 'Making Exercise One: "Selfie"'   # optional
  type: discussion                     # or "assignment"; default discussion
  extra_credit: false                  # true -> points sent as 0
  close: 2027-03-21                    # optional explicit lock date
  hard_close: false                    # lock at the due date
  rubric: true                         # attach the Making Exercise rubric
  interview: sullivan                  # optional key into course.yml interviews
---
```

Required: `module`, `week_start`, `due`, `points`. The graded item's title is
`discussion_title`, else `"Exercise Discussion: " + module` for a discussion
or the page `title` for an assignment.

The body is split at a line that is exactly `### Discussion` (or
`### Submission` for `type: assignment`): everything above is the Canvas
page, everything below is the discussion prompt / assignment description. With
no such line there is no graded item.

Links: relative links resolve against the file's own folder and point at the
public site — `../img/x.png` in `exercises/one_selfie.md` becomes
`{site_base}/img/x.png`, `two_comic` becomes `{site_base}/exercises/two_comic`,
`foo.md` becomes `foo.html`. Absolute URLs, `#anchors` and `/…` paths are left
alone.

A listed exercise file that doesn't exist yet is skipped with a `[missing]`
line; one without a valid `canvas:` block stops the run (all such files are
listed at once).

### What the deployer reads from `index.md`

- Week headings must be `### {Week label}: …` — e.g.
  `### Week Two: Selfie (Monday, January 18)` — where the week label is the
  part of the module name before `:`. The readings run to the next `###`
  heading; a `#### Explore` sub-list is kept.
- Bullets starting `**Featured Guest:` or `**[Making Exercise …` (also
  `Optional Making Exercise`) are left off the readings page; everything else
  is kept.
- A week whose heading is missing simply gets no `## Readings` section.

## course.yml keys

| Key | Meaning |
| --- | --- |
| `site_base` | Public site URL that relative links point to. |
| `syllabus_file` | `index.md` (repo root). |
| `welcome_file` | Repo-root markdown deployed as "Welcome! (Read this first!)", first item of the first week. |
| `assignment_groups` | `{exercises: Making Exercises, other: Course Requirements}`. |
| `weeks` | Stems in order (`exercises/introductions`, …). Each gets a readings page. |
| `extra` | Stems after the weeks (`exercises/reflection`); no readings page. |
| `breaks` | `{module, week_start, after, text}` per break module. |
| `activity_verification` | `{name, points, open, due, module_of}`. |
| `rubric` | `{title, criteria: [{description, long, points}]}`; each criterion gets Full Marks / No Marks ratings. |
| `interviews` | `key: {guest, video, captions}`; paths relative to `canvas/`, `null` if none. |
| `pdfs` | `stem: [path, …]`; a path, or `{file, title}` for custom link text (default: file name without extension). |
| `expect_course_code` | Optional: abort unless the Canvas course code contains this string. |
| `course_image` | Dashboard card image, relative to `canvas/`. With `--all` or `--course-image` it is uploaded to **Files → Course Image** (only when its SHA-256 changes) and set as the course image. |

The course image (`course_image.png`, 1048×584, four times Canvas's 262×146
card) is the site header's quilt panel without its label, rendered from
`tools/course_image.html`:

```
"C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new --hide-scrollbars ^
  --window-size=1048,584 --screenshot=%CD%\course_image.png tools\course_image.html
```

Every page the deployer writes starts with a band in the same quilt fabrics
(violet binding, a sunflower "Critical Making" label, a raspberry stitch
line), set in `converter.py`. Canvas strips stylesheets and web fonts, so
the band uses inline colours and borders only.

## Media workflow (Canvas-only)

Interview videos, captions and reading PDFs live under `canvas/media/`, which
is **gitignored** — they are never committed and never go on the public site.

- PDFs upload to Canvas **Files → Readings**; videos to **Files →
  Interviews**, using Canvas's three-step upload, streamed from disk (the
  100–850 MB videos are never loaded into memory).
- `.state.json["files"]` records `{id, sha256, size, mtime}` per file. A file
  whose SHA-256 is unchanged is not re-uploaded (size + mtime unchanged means
  it isn't even re-hashed). Re-exporting a video uploads it again, replacing
  the same-named file.
- An uploaded video is embedded the way Canvas's editor does it:
  `<iframe … data-media-type="video" src="/media_attachments_iframe/{file_id}?type=video&amp;embedded=true" …>`.
- Captions (`.vtt`, or `.srt`) are attached with
  `PUT /api/v1/media_attachments/{file_id}/media_tracks` (locale `en`, kind
  `subtitles`) after all uploads. Canvas needs time to process a new video
  first, so the call is retried (5 s, 15 s, 30 s); if Canvas still isn't
  ready the run prints `[captions pending]`, records it in `.state.json`, and
  carries on — the next deploy retries. If captions stay pending, add them by
  hand in the Canvas video player.

**Missing media never fails a run.** A configured PDF that doesn't exist is
left off the page; a missing video (or `video: null`) gets the placeholder
*"The interview with {guest} will be posted here."* — dry run and live alike,
with a `[missing media]` line. A file that an earlier run did upload, and that
is missing only from this computer, is not taken out: the copy in Canvas
stays, with a `[kept]` line.

### Hand-uploading an interview (fallback)

If a video can't go through the deployer (e.g. it isn't ready yet), embed it
by hand: open that week's **Readings + Interview** page in Canvas, replace the
placeholder with the video (Upload/Record Media or Course Media), and save.
Later deploys keep that embed in place of the placeholder (they match
`VIDEO_EMBED_RE`, also when Canvas's editor leaves it inside the
placeholder's `<em>`). If a video embed is found somewhere unexpected, the
page is left untouched (`[kept] … page left as is`). Once the file is in
`canvas/media/` and configured, the deployer's own upload replaces the hand
embed.

## Deploy order

1. **Dry run.** `deploy.py --all --dry-run`; read the summary and skim
   `preview/`.
2. **Deploy unpublished.** `deploy.py --all` — opens the sign-in window,
   then creates everything, unpublished, and uploads the media (the first
   run takes a while).
3. **Review in Canvas** (modules, pages, videos, captions, rubric, dates).
4. **Publish.** `deploy.py --all --publish`.

**Every later redeploy must also pass `--publish`** (e.g.
`deploy.py --week one_selfie --publish`): a run without it sends
`published: false` and pulls the redeployed pages, discussions and
assignments back to unpublished.

## Live content is frozen

A module is live from 00:00 ET on its `week_start`; live modules are skipped
with a `[frozen]` line (`--week` on a live week exits non-zero). Activity
Verification freezes at its `open` date and break modules at their
`week_start`. The Syllabus page is always updated by `--all`. Use `--force`
(ideally with `--week`) for a deliberate fix to something live. On the Update
Canvas page these are the weeks marked **Open to students**.

The Making Exercise rubric is shared by every week that uses it, so an edit
to it in `course.yml` would reach the open weeks too. While a week that uses
the rubric is open, the rubric is left as it is in Canvas (`[frozen] rubric
… not changed`), the weeks sent are noted as still having the old one, and
`--force` sends it.

## The state file

`canvas/.state.json` (gitignored) holds the Canvas ids per stem
(`module_id`, `readings_url`, `page_url`, `discussion_id`, `assignment_id`,
`rubric_association_id`), plus `welcome_url`, `syllabus_url`,
`activity_verification_id`, `breaks`, `rubric` (`id`, criteria hash),
`files` and `captions`. It is written after every module of a live run, so a
run that fails or is stopped part-way keeps what it did. Without it, every upsert falls back to matching by exact
title, so deleting it is safe but re-uploads all media (the file hashes are
lost) — back it up rather than delete it.

`canvas/.session.json` (also gitignored) is separate, and exists only if
`.env` says `CANVAS_STAY_SIGNED_IN=yes`: it holds only the saved sign-in, and
deleting it just means signing in again.

`canvas/.deployed.json` (also gitignored) is the record the Update Canvas
page compares against: what each live deploy sent, per week. See
[What it keeps](#what-it-keeps-and-who-can-reach-it).

All of these are written through `fileio.py`: to a temporary file that is
then swapped in, tried again for a moment if another program has the file
open. A run that fails still saves each of them; if one cannot be saved, the
run says which.

The rubric is created once (with the first exercise that asks for it) and
then associated with each exercise's assignment for grading. Editing the
rubric in `course.yml` updates it in Canvas on the next deploy. Its total
should equal the exercise points: if not, Canvas sets the points to the
rubric total (the deployer warns). Extra-credit exercises get the rubric
without using it for grading.

## Tests

```
.venv\Scripts\python -m pytest canvas
```

from the repo root. Nothing in the suite touches the network or the real
course: it has its own fixture course in `canvas/tests/fixtures/course/`, and
its own fake Canvas.

- `tests/mock_canvas.py` is a small Canvas on `127.0.0.1` that treats a
  browser session as Canvas does: 401 without the session cookie, 422
  without the CSRF header, `while(1);` in front of the JSON. `test_live_http.py`
  runs whole deploys against it.
- `test_browser_login.py` signs in to it through the real Chrome or Edge on
  this computer, headless and in a throwaway profile. Those tests are skipped
  if no browser is found; leave them out with `-m "not real_browser"`.
- `test_changes.py` covers the record and the comparison; `test_gui.py` asks
  the page's server what the page asks it, over HTTP, and runs updates
  through it against the fake Canvas. The page's own script (`gui.html`) is
  not run by the suite.
- The rest use `responses` and fake clients.

## Troubleshooting

- **"signing in needs Google Chrome or Microsoft Edge"** — install Chrome, or
  set `CANVAS_BROWSER` to your browser's path.
- **The window is open but the run doesn't move on** — it waits (up to 20
  minutes) until that window is signed in to Webcourses; finish there, as far
  as the Dashboard. Closing the window ends the run.
- **"this program can't reach webcourses.ucf.edu to check the sign-in"** —
  the browser got through but Python didn't; the message ends with the
  reason. On a network that inspects secure traffic it is usually a
  certificate Python doesn't trust: try another network or the VPN.
- **"didn't open for signing in"** — a managed computer may not let another
  program drive its browser. Point `CANVAS_BROWSER` at a different one.
- **401 reading the course** — the account you signed in with can't open that
  course: check `CANVAS_COURSE_ID`, or `--sign-in` as its instructor.
- **404** — wrong `CANVAS_COURSE_ID`.
- **422 "Invalid Authenticity Token"** — the session has gone stale in a way
  Canvas didn't report as signed out: `--sign-in` (on the page, **Sign out**
  and sign in again) for a fresh one.
- **It asks me to sign in every time I start it** — as intended: the sign-in
  is not kept on this computer. `CANVAS_STAY_SIGNED_IN=yes` in `.env` changes
  that ([Signing in](#signing-in)).
- **Failed part-way** — rerun; every write is an idempotent upsert.
- **"[kept] … is not on this computer; the copy already in Canvas stays"** —
  a video, caption or PDF that was uploaded before is missing from
  `canvas/media/` here (another computer, a cleared folder). Its links keep
  pointing at the copy in Canvas. A file that was never uploaded is left
  off, as before, with a `[missing media]` line.
- **"… is not on this computer, so the course image was not sent"** — the
  same for the course image when it is the only thing asked for.
- **A row says "Can't be read"** — the message names the file and the line.
  The usual cause is a colon in an unquoted value between the `---` lines:
  put the value in quotes.
- **The page says "Update Canvas has stopped"** — the console window was
  closed. Start `update-canvas.bat` again; a new page opens.
- **The page shows a week as Changed that you didn't touch** — open **See
  changes**: something it draws on moved (its readings in `index.md`, the
  rubric or its PDFs in `course.yml`, a media file).
- **`zoneinfo` errors on Windows** — reinstall requirements (`tzdata`).
