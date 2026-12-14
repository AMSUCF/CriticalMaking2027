# The Course Courier Guide

*Your course lives in a folder of plain text files. Course Courier flies it
to Canvas.*

Hello! This guide is written to be read from the top, once, with a cup of
something warm. After that it works as a look-it-up book: every heading
stands on its own.

- [What this is](#what-this-is)
- [Start it up](#start-it-up)
- [A tour of the page](#a-tour-of-the-page)
- [Your first delivery (with the sample course)](#your-first-delivery-with-the-sample-course)
- [The everyday loop: edit, look, send](#the-everyday-loop-edit-look-send)
- [Getting your own course in](#getting-your-own-course-in)
- [Importing a course from Canvas](#importing-a-course-from-canvas)
- [How a course folder is laid out](#how-a-course-folder-is-laid-out)
- [Writing pages](#writing-pages)
- [Dates](#dates)
- [Draft, Published and "Open to students"](#draft-published-and-open-to-students)
- [Signing in, and what is kept where](#signing-in-and-what-is-kept-where)
- [The command line (optional)](#the-command-line-optional)
- [When something goes wrong](#when-something-goes-wrong)
- [What it does not do](#what-it-does-not-do)

---

## What this is

Canvas is a fine place for students to *take* a course and a slow place to
*write* one. Course Courier lets you write the course as ordinary files on
your own computer:

- each **page**, **discussion** and **assignment** is one Markdown file,
- each **module** is one folder,
- one small file, `course.yml`, says what order the modules go in.

Then a page in your browser shows you **what has changed since Canvas last
saw it**, and sends it: one module, just what changed, or the entire course.

Three promises it keeps:

1. **It never deletes anything in Canvas.** Delete a file here and the page
   in Canvas stays until *you* remove it there.
2. **It never touches what students can already see unless you say so,**
   one module at a time, with a button that says "Update anyway…".
3. **It never sees your password, and it does not keep your sign-in.**
   You sign in to Canvas in a normal browser window, the way you always
   do. The tool holds that sign-in only while it is running, and writes it
   nowhere unless you tick **Stay signed in**.

> **Be kind to yourself: practise first.** This is a young tool. Before you
> point it at a course with students in it, send the sample course (or your
> own) to an empty practice course, a "sandbox", and look at what arrives.

---

## Start it up

You need two things on your computer:

- **Python 3.11 or newer** ([python.org/downloads](https://www.python.org/downloads/)).
  On Windows, tick *Add python.exe to PATH* in the installer.
- **Chrome or Edge.** Any recent version. It is used for one thing only:
  the window you sign in to Canvas with.

Then:

| On… | Do this |
| --- | --- |
| Windows | Double-click `start.bat` |
| a Mac | Double-click `start.command` (the first time: right-click, *Open*) |
| Linux, or any terminal | `./start.sh` |

The first start takes a minute or two: it builds a private corner for
itself (a folder called `.venv`) and downloads the few things it needs.
Every start after that is quick.

A small black window stays open, and **the page opens in your browser.**
The black window *is* the program; the page is just its face. Keep the
window open while you work. When you are done, choose **Shut down** at the
bottom of the page.

---

## A tour of the page

Yes, it looks like 1998. That is on purpose. Under the starfield it is a
perfectly sensible page, and it folds down to fit a phone. If the movement
is not for you, press **Calm mode** at the top: everything holds still, and
it remembers.

**The sorting office** (the big window) answers one question in lights:
*what needs sending?* Below the sign is the button it suggests, and the
other choice beside it.

**The route: module by module** lists your modules in order. Each has a
stamp:

| Stamp | It means |
| --- | --- |
| **Up to date** | Canvas has exactly what your files say. |
| **Changed** | You edited something since the last send. The row says what. |
| **Not in Canvas yet** | It has never been sent. |
| **No record yet** | It is in Canvas, but this page did not put it there (or lost its notes), so it has nothing to compare with. |
| **Can't be read** | There is a mistake in a file. The row says which file and where. |
| **Open to students** | Students can see this module right now. It is left alone unless you insist. |

Every row has **Look inside** (or **See changes**): each page as Canvas
will show it, its dates and points, and, for anything edited, the old words
struck through beside the new. Nothing is sent by looking.

**The rest of the course** is the three things that are not modules: pages
and assignments that sit *outside the modules* (the home page, say), the
*syllabus*, and the *course settings* (assignment groups and the picture on
the course card).

**On the right:** which course folder is open (switch here), which Canvas
course it goes to and whether you are signed in, a counter of parcels
delivered (it is a real number: parts of a course sent from this computer),
and a tip of the day.

---

## Your first delivery (with the sample course)

The tool arrives with a pretend course, **BASK 101: Underwater Basket
Weaving**, in the folder `sample-course/`. Every file in it is full of
notes explaining itself. It is there to be poked.

1. **Make an empty course in Canvas** to practise on. Many schools let you
   create a "sandbox" from the Canvas dashboard (*Start a New Course*); if
   yours does not, ask whoever looks after Canvas for one.
2. **Copy its address** from the browser's address bar. It looks like
   `https://yourschool.instructure.com/courses/12345`.
3. On the Course Courier page, **paste it** into *The address of your
   course in Canvas* and press **Connect**.
4. Press **Send the entire course**. Choose **Draft** (students would see
   nothing, if there were any) and **Send now**.
5. **A browser window opens.** Sign in to Canvas there as usual, two-step
   codes and all. When you are in, the window closes by itself and the
   sending starts. You will not be asked again until you shut the Courier
   down (or Canvas ends the sign-in, a day or so later at most schools).
6. Watch the parcels go. When the sign says **Delivered!**, press **See it
   in Canvas** and have a look around the Modules page.

Now the fun part. Open
`sample-course/modules/week-1-reeds/first-weave.md` in any text editor,
change `points: 20` to `points: 25`, save, and come back to the page. It
has already noticed: *Only Week 1: Reeds and Rivers has changed.* Press
**See changes**, then **Send**.

That is the whole tool.

---

## The everyday loop: edit, look, send

1. **Edit** a file in your course folder. Any editor will do: Notepad,
   TextEdit, VS Code, Obsidian.
2. **Look** at the page. It re-reads your files whenever you come back to
   its tab (or press **Look again**). The sign tells you what differs.
3. **Send.** The suggested button sends exactly what changed and nothing
   else.

**One module, or the entire course?** Trust the suggestion. It suggests
*one module* when one changed, *these 3* when three did, and *the entire
course* when everything did or nothing has been sent yet. Sending the
entire course when little has changed does no harm; it is just slower.
Reach for it when you want to put Canvas back in step after someone edited
things there by hand.

**Stopping.** A send can be stopped with **Stop at the next safe moment**.
What was already delivered stays delivered; the rest shows as still
needing to go.

---

## Getting your own course in

Three ways. All three end with a folder like the sample's.

| You have… | Use… |
| --- | --- |
| A course already built in Canvas | **Import from Canvas** (next section) |
| Nothing yet, or a syllabus in a Word file | **Start a new course**: you get a copy of the sample with your title on it, to rewrite a page at a time |
| A course folder already (from a colleague, or in Dropbox or a git repository) | **Open a course folder** and type where it is |

New and imported courses are put in the tool's `courses/` folder. A course
folder is just a folder: move it wherever you like afterwards and use
**Open a course folder** to point the tool at its new home.

---

## Importing a course from Canvas

This turns a course that already lives in Canvas into a folder of files you
can edit. Canvas is not touched: you work from a copy it hands you.

**1. Ask Canvas for the copy.** In the course: *Settings*, then *Export
Course Content* on the right, choose *Course*, and *Create Export*. When it
finishes (big courses take a few minutes) download the file. Its name ends
in `.imscc`.

**2. Give it to the pigeon.** Press **Import from Canvas** and choose the
file, or drag it onto the box. For a very large export (lots of video) you
can type where the file is instead, and it is read where it sits.

**3. Look at what was found.** You are shown the course's title, how many
modules, pages, assignments, discussions and files it holds, and a plain
list of **what will not come across**. Name the new folder and press
**Import it**.

**4. Read the notes.** When it finishes, the new course is open on the
page, with a list of anything worth a second look.

### What comes across

- **Modules**, in order, with their names, opening dates, and whether they
  were published.
- **Pages, assignments and discussions**, as Markdown, with their points,
  due and availability dates, assignment groups and how work is handed in.
  The course's front page is marked `front_page: true`.
- **Text headers, links to other sites and files** listed in modules.
- **The syllabus**, the **assignment groups** and their weights, **rubrics**
  (and which assignments use them) and the **picture on the course card**.
- **Files** the course uses (pictures, PDFs, videos with their captions),
  in the folders they had in Canvas, if you leave *Bring the files too*
  ticked.
- **Links between parts of the course**, rewritten as links between the
  files.

Every imported `course.yml` and `module.yml` is written with notes in it,
like the sample's, so you can find your way around.

### What stays behind

Quizzes, announcements, external tools, calendar events, groups and
anything else this tool does not handle are not imported. They are still in
Canvas, exactly where they were. Where one sat in a module, the imported
`module.yml` has a `#` note saying what it was, and the page lists every
one of them when the import finishes. A link in a page to something that
stayed behind keeps pointing at it in Canvas.

### Then what?

> **Send an imported course to a *new, empty* Canvas course first.**
> Sending it back to the course it came from would replace every page there
> with this tool's version of it. That is the whole point eventually, but
> look at the result somewhere safe before you do it to a live course.

Imported pages are tidied into Markdown. Most come through looking just as
they did. Pages built from elaborate hand-made HTML (coloured boxes, tabs,
many-columned layouts) keep their HTML where Markdown has no way to say the
same thing, so those files will look busier. They still work.

---

## How a course folder is laid out

```
my-course/
  course.yml              <- the front desk: title, time zone, order of modules
  syllabus.md             <- becomes the Canvas Syllabus
  modules/
    week-1-reeds/         <- one folder = one Canvas module
      module.yml          <- its name, opening date, and what is in it
      overview.md         <- a page
      show-your-reeds.md  <- a discussion
      first-weave.md      <- an assignment
  pages/
    home.md               <- a page that is in no module
  files/                  <- PDFs, pictures, videos
  .courier/               <- the tool's own notes. Leave it be.
```

The names of folders and files are yours to choose. Students never see
them; they see the `title:` inside.

### course.yml

```yaml
# Lines that start with # are notes to yourself. The tool skips them.

title: "BASK 101: Underwater Basket Weaving"
time_zone: America/New_York      # every date in the course is read in this zone

# The modules, top to bottom. Each name is a folder inside modules/.
# To reorder the course, reorder these lines.
modules:
  - start-here
  - week-1-reeds
  - week-2-patterns

# Things that are in the course but in no module.
not_in_modules:
  - page: pages/home.md

# Optional: how the final grade is divided.
assignment_groups:
  - name: Participation
    weight: 30
  - name: Baskets
    weight: 70
```

### modules/week-1-reeds/module.yml

```yaml
title: "Week 1: Reeds and Rivers"
opens: 2027-01-11                # students can't get in before this day

# What is in the module, top to bottom.
items:
  - header: "Read"                         # a line of text
  - page: overview.md                      # a file in this folder
  - file: ../../files/basket-anatomy.pdf   # ../../ climbs out to the course folder
    title: "Basket anatomy (PDF)"
  - link: https://en.wikipedia.org/wiki/Basket_weaving
    title: "Basket weaving, on Wikipedia"
    indent: 1                              # stepped in one level
  - header: "Make"
  - discussion: show-your-reeds.md
  - assignment: first-weave.md
```

### An assignment: first-weave.md

```markdown
---
title: "First Weave"
points: 20
due: 2027-01-17
submit: [upload, url]        # a file, or a link
group: Baskets               # which assignment group it counts towards
---

Weave a flat mat, at least ten reeds by ten, **under water**.

Hand in a photo of the finished mat.
```

The part between the two `---` lines is the **settings**. Everything after
is the **text** students read. A *page* needs only `title:`. A *discussion*
with `points:` is graded; without, it is not.

Every setting there is, with what it does, is in
[Every setting, explained](FORMAT.md).

> **Two things YAML is fussy about.** Indent with spaces, never tabs. And
> if a value has a colon in it, wrap it in quotes:
> `title: "Week 1: Reeds and Rivers"`. If you slip, the page tells you which
> file and which line.

---

## Writing pages

The text is **Markdown**: plain writing with a few marks in it.

```markdown
## A heading

A paragraph with **bold**, *italics* and a [link](https://example.com).

- a list
- of things

1. numbered
2. steps

| A table | Looks like this |
| ------- | --------------- |
| cell    | cell            |

<!-- A note to yourself. This never leaves your computer. -->
```

**Linking to your own course.** Link to the *file*, and the tool swaps in
the right Canvas address when it sends:

```markdown
See the [Week 2 overview](../week-2-patterns/overview.md).   <- another page
Check [the syllabus](../../syllabus.md).                      <- the Syllabus
Jump to [Week 2](../week-2-patterns/module.yml).              <- a module
Your [Grades](canvas:grades) are here.                        <- a part of Canvas itself
```

**Pictures, files and video.** Put them in `files/`, and point at them.
They are uploaded for you, once, and again only if the file changes.

```markdown
![A weave diagram](../../files/weave-diagram.png)    <- a picture (the words are its description for screen readers)
Download the [handout](../../files/handout.pdf).     <- a file to download
![Interview with a basket](../../files/talk.mp4)     <- a video, in Canvas's own player
```

Captions: put `talk.vtt` (or `talk.srt`) beside `talk.mp4` and it becomes
the video's English captions. `talk.es.vtt` would be Spanish.

Paths start from the folder the file you are writing is in. `../` means
"up one folder". From a file in `modules/week-1-reeds/`, the course folder
is two steps up: `../../`.

**When Markdown is not enough**, write HTML straight into the file. It is
passed through as written.

---

## Dates

Write `2027-01-24`, or `2027-01-24 17:00` for a particular time (24-hour
clock). They are read in the course's `time_zone`, so daylight saving is
taken care of.

| Setting | A date with no time means |
| --- | --- |
| `opens` | the very start of that day |
| `due`, `closes` | 23:59 that day (change it with `due_time` in `course.yml`) |

Teaching the course again next year? Change the dates in the files and send.

---

## Draft, Published and "Open to students"

Every send asks: **Draft** or **Published**?

- **Draft**: for building. New things arrive *unpublished*. Draft never
  *hides* anything: whatever students can already see stays seen.
- **Published**: for a course that is running. Modules, pages, discussions
  and assignments are published. A module with an `opens:` date still stays
  shut until that day, because Canvas enforces it.

To keep one thing hidden in a published course (notes to yourself, an
answer key), give it `published: false` in its settings.

**"Open to students"** is the tool looking after you. A module gets that
stamp when all three are true: it was sent as Published, the Canvas course
itself is published, and its opening day has passed. From then on:

- it is left out of "send what changed" and "send the entire course",
- its changes are listed as *waiting*,
- and the only way to send them is that module's own **Update anyway…**
  button, which says plainly that students will see the change at once.

So you can always fix a typo in a live week. You just cannot do it by
accident.

---

## Signing in, and what is kept where

**Signing in.** The tool opens a Chrome or Edge window at your school's
Canvas, and you sign in to *Canvas*, not to the tool. It then works as you,
with the same powers you have in the browser.

**How long it lasts.** The sign-in lives in the running program's memory
and nowhere else. Send as many times as you like while the page is open;
**Shut down** the Courier (or close its black window) and the sign-in is
forgotten, so the next time you start it, the first send opens the sign-in
window again. Canvas also ends a sign-in by itself after a while (a day or
so, at most schools); then the window simply opens again. **Sign out** on
the page ends it sooner, at Canvas as well as here.

**Stay signed in (optional).** If signing in every time you start the tool
is a nuisance, and the computer is yours alone, tick **Stay signed in** in
the *Canvas* window on the right. From then on the sign-in is also kept in a
file, `.session.json`, in the tool's folder, and the tool picks it up the
next time it starts. Untick the box, or press **Sign out**, and that file is
deleted there and then. Leave the box alone on a shared or borrowed
computer: anyone who can read that file is signed in to Canvas as you
until the sign-in ends.

**What is kept on your computer:**

| Where | What | Share it? |
| --- | --- | --- |
| `.session.json`, in the tool's folder: only while **Stay signed in** is ticked | Your Canvas sign-in | **Never.** It is as good as your password while it lasts. |
| `.courier/`, in each course folder | Which Canvas course the folder goes to, and what was last sent | No need. It only means something on this computer. |
| `.courier-settings.json`, in the tool's folder | Which course folders you have opened; the counter; whether **Stay signed in** is ticked | No need. |

If you keep your course in git, none of these are committed: each is listed
in a `.gitignore` already.

Lose the `.courier` drawer and nothing is lost in Canvas. The page will say
*No record yet*; send the course once, or press **Canvas already matches my
files**, and it is back in step.

**The page itself** is served only to your own computer, and locked with a
key that changes each time you start the tool. Nothing is sent anywhere but
your school's Canvas.

---

## The command line (optional)

Everything the page does can be typed. From the tool's folder (on Windows
write `start.bat` where this says `./start.sh`):

```sh
./start.sh                          # open the page (same as double-clicking)
./start.sh check                    # what has changed since the last send
./start.sh send week-1-reeds        # send one module, as a draft
./start.sh send --all --publish     # the entire course, published
./start.sh send --all --dry-run     # send nothing; write what would go to .courier/preview/
./start.sh connect https://yourschool.instructure.com/courses/12345
./start.sh import ~/Downloads/my-course-export.imscc
./start.sh new "HIST 210: The History of Baskets"
./start.sh --course ~/Documents/my-course check     # work on another folder
./start.sh sign-in                  # sign in and check the connection, sending nothing
./start.sh sign-out                 # end the sign-in, at Canvas too
./start.sh stay-signed-in on        # the "Stay signed in" box (off turns it off again)
```

`--force` on `send` is the command line's "Update anyway…".

Each command is its own short run of the program, and a sign-in lasts only
as long as the run that asked for it. So, typed, every `send` opens the
sign-in window, unless **Stay signed in** is on.

---

## When something goes wrong

| What you see | What to do |
| --- | --- |
| **"Course Courier needs Python 3.11 or newer"** | Install Python from python.org (on Windows, tick *Add python.exe to PATH*) and start again. |
| **A stamp says "Can't be read"** | The row names the file and the line. Nine times in ten it is a tab instead of spaces, or a colon in a title without quotes round it. |
| **No browser window opens to sign in** | The tool looks for Chrome or Edge. If yours is somewhere unusual, set the environment variable `CANVAS_BROWSER` to the browser's full path before starting. |
| **"Canvas answered 401" or "403"** | Your session ended, or you are not a teacher in that course. Press **Sign out**, then send again and sign in afresh. |
| **It asks me to sign in every time I start it** | That is how it is meant to work: the sign-in is not kept on your computer. On a computer that is yours alone, tick **Stay signed in** (see *Signing in, and what is kept where*). |
| **"Canvas answered 404"** | The address you connected goes to a course that is not there (or that you cannot see). Check it with **Send somewhere else…**. |
| **Everything says "Not in Canvas yet", but it is there** | The folder has been connected to a different Canvas course, or the `.courier` drawer is gone. The next send finds things again by their titles and updates them in place. |
| **A link was left out** | It pointed at a file that is not in the course folder, or a page not listed in any module. The row's note says which. |
| **The send stopped half way** | Nothing is broken. What went is recorded; press **Try again** and it carries on with the rest. |
| **The page says "Course Courier has stopped"** | The black window was closed. Start the tool again. |
| **Two things in Canvas with the same name** | The tool finds things by title the first time it meets them. If Canvas already had two "Week 1 Overview" pages, it updated the first. Rename or remove the spare in Canvas. |

Still stuck? **Everything the pigeon said**, under the progress bar, is the
full log of the last send. It is the thing to copy when asking for help.

---

## What it does not do

It does not read, write or touch: quizzes and question banks,
announcements, groups, outcomes, external tools (LTI), the gradebook, or
student work. All of that carries on in Canvas as before.

It does not delete. It does not notice edits made by hand in Canvas (the
next send of that module simply replaces them with what your files say).

And it has, so far, been tested against a pretend Canvas far more than
against real ones. That is what the sandbox is for.

*~ Happy weaving ~*
