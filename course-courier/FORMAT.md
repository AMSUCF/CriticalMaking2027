# The course folder, field by field

This is the reference. For a gentler start, read [GUIDE.md](GUIDE.md) and
poke around in `sample-course/`, where every file is commented.

A course is one folder of plain text files:

```
my-course/
  course.yml                the course-wide settings and the order of the modules
  syllabus.md               the Canvas Syllabus
  modules/
    week-1-reeds/           one folder per Canvas module
      module.yml            the module's name, opening date and list of items
      overview.md           a page
      show-your-reeds.md    a discussion
      first-weave.md        an assignment
  pages/                    (by habit) pages that are not in any module
    home.md
  files/                    (by habit) PDFs, images, videos and captions
  .courier/                 kept by the tool; never edit, never commit
```

Only `course.yml`, and whatever it and the `module.yml` files name, is read.
A file nobody names is ignored (the page mentions it, in case it is a slip).

## course.yml

| Key | Needed | Meaning |
| --- | --- | --- |
| `title` | yes | The course's name as this tool shows it. Canvas keeps its own name. |
| `time_zone` | yes | An IANA zone, such as `America/New_York`. Every date in the course is read in it. |
| `modules` | yes | The module folders under `modules/`, in the order Canvas should list them. |
| `syllabus` | no | The Markdown file for the Canvas Syllabus. Default `syllabus.md`, if there is one. |
| `not_in_modules` | no | Items that belong to the course but to no module: a list like a module's `items` (`page`, `discussion` and `assignment` only), paths from the course folder. |
| `assignment_groups` | no | A list of `{name, weight}`. `weight` is optional; if any group has one, Canvas is told to weight the final grade by group. Groups that items name but this list does not are created without a weight. |
| `rubrics` | no | Rubrics by name (below). |
| `course_image` | no | The dashboard card picture, a path from the course folder. |
| `due_time` | no | The time of day for a `due` or `closes` given as a date alone. Default `23:59`. |
| `banner` | no | `{label, color, accent}`: a coloured band with a label at the top of every page and prompt. Off unless given. |
| `expect_course_code` | no | A safety catch: sending stops unless the Canvas course's code contains this text. |

### A rubric

```yaml
rubrics:
  Weaving rubric:
    criteria:
      - name: Craft                 # the criterion's short name
        details: Tight, even weave  # optional longer description
        points: 5
        ratings:                    # optional; without it: Full marks / No marks
          - {name: Watertight, points: 5}
          - {name: Leaky, points: 3, details: "Holds some water"}
          - {name: Sunk, points: 0}
```

## modules/NAME/module.yml

| Key | Needed | Meaning |
| --- | --- | --- |
| `title` | yes | The module's name in Canvas. |
| `opens` | no | A date: students cannot get in before it (from 00:00). |
| `published` | no | `false` keeps the module unpublished even when the course is sent as Published. |
| `items` | yes | What is in the module, top to bottom (may be an empty list). |

Each entry of `items` has exactly one of these keys, and may add `indent`
(0 to 5) to step it in:

| Entry | Meaning |
| --- | --- |
| `page: FILE.md` | A Canvas page. |
| `discussion: FILE.md` | A discussion, graded if the file gives `points`. |
| `assignment: FILE.md` | An assignment. |
| `header: TEXT` | A line of text. |
| `link: URL` with `title: TEXT` | A link to another site. |
| `file: PATH` with optional `title: TEXT` | A file to download. |

Paths are from the module's own folder (`overview.md`, `../../files/map.pdf`).
The same file may be listed in more than one module: it is one thing in
Canvas, shown in each.

## A page, discussion or assignment file

Front matter between `---` lines, then the text in Markdown.

| Key | For | Meaning |
| --- | --- | --- |
| `title` | all, needed | Its name in Canvas. |
| `published` | all | `false` keeps it unpublished even when the course is sent as Published. |
| `front_page` | page | `true`: this is the course's Front Page. It is set when the page is sent as Published (Canvas refuses an unpublished front page). Students see it as the home page if the course's home is set to *Pages Front Page* in Canvas. |
| `points` | discussion, assignment | Points possible. A discussion without it is ungraded. |
| `due` | discussion, assignment | Due date. |
| `opens` | discussion, assignment | Students cannot take part before this. |
| `closes` | discussion, assignment | Nothing is accepted after this. |
| `group` | graded items | The assignment group, by name. |
| `rubric` | graded items | A rubric from `course.yml`, by name. |
| `submit` | assignment | How work is handed in: a list of `upload`, `text`, `url`, `media`; or `none` (nothing handed in in Canvas) or `on_paper`. Default `[upload]`. |
| `file_types` | assignment | For `upload`: the allowed extensions, such as `[pdf, docx]`. |
| `grading` | graded items | `points` (default), `pass_fail`, `percent`, `letter_grade`, `gpa_scale` or `not_graded`. |

### Dates

`2027-01-24` or `2027-01-24 17:00` (24-hour), in the course's `time_zone`.
A date alone means the start of that day for `opens`, and `due_time` (default
23:59) for `due` and `closes`.

### The text

Markdown (CommonMark, with tables). HTML is passed through as written, for
anything Markdown cannot say.

| You write | Canvas gets |
| --- | --- |
| `[the guide](../../files/guide.pdf)` | The file is uploaded to Canvas Files (under the same folders as below `files/`) and the link points at it. |
| `![A diagram](../../files/weave.png)` | The picture is uploaded and shown. |
| `![Interview](../../files/talk.mp4)` | The video (or audio: `.mp3`, `.m4a`, `.wav`) is uploaded and shown in Canvas's player. `talk.vtt` or `talk.srt` beside it becomes its English captions; `talk.es.vtt` its Spanish ones. |
| `[Week 2 overview](../week-2/overview.md)` | A link to that page, discussion or assignment in Canvas. |
| `[the syllabus](../../syllabus.md)` | A link to the Canvas Syllabus. |
| `[Week 2](../week-2/module.yml)` | A link to that module on the Modules page. |
| `[Grades](canvas:grades)` | A link inside the Canvas course: `canvas:` and the end of the address (`modules`, `grades`, `announcements`, `quizzes`, …). |
| `https://…` links, `#anchors`, `mailto:` | Left exactly as written. |

Paths are from the file's own folder. A linked file that is not on this
computer is reported, and its link is left out (the words stay).

## What the tool keeps: `.courier/`

Inside the course folder, written by the tool, and private to this computer:

| File | What it is |
| --- | --- |
| `connection.json` | The Canvas address and course number this folder is sent to. |
| `state.json` | The Canvas id of everything already sent, so an update changes it in place. |
| `sent.json` | What was last sent, part by part: what the page compares your files with. |

The folder carries its own `.gitignore`, so none of it is committed if the
course folder is a git repository. Deleting it loses nothing in Canvas: the
next send finds everything again by its title.

These notes belong to one Canvas course. Connect the folder to a different
course and they count for nothing there: everything shows as not in Canvas
yet, and the first send finds or makes each thing afresh.

## What is not handled

Quizzes, question banks, announcements, groups, outcomes, external tools
(LTI) and the gradebook are not read, written or touched. Nothing is ever
deleted from Canvas: a page whose file you delete stays in Canvas until you
remove it there. (A line taken out of a module's `items` *is* taken out of
the module, if this tool put it there.)
