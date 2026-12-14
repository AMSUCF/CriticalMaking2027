"""Course Courier from the command line.

    python -m courier                    open the page in your browser
    python -m courier check              what has changed since the last send
    python -m courier send --all         send the whole course (as a draft)
    python -m courier send week-1-reeds syllabus --publish
    python -m courier send --all --dry-run
    python -m courier connect https://school.instructure.com/courses/1234
    python -m courier import my-export.imscc
    python -m courier new "My Course"
    python -m courier sign-in | sign-out
    python -m courier stay-signed-in on | off

Everything works on the course that is open (the one the page last showed);
--course FOLDER picks another.

A Canvas sign-in lasts as long as the command that asked for it: nothing
about it is kept on this computer, so each command that talks to Canvas
opens the sign-in window. `stay-signed-in on` keeps it in a file between
commands instead, until `sign-out` or `stay-signed-in off`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _course(args) -> Path:
    from . import workspace
    if args.course:
        path = Path(args.course).expanduser()
        if not workspace.is_course(path):
            raise SystemExit(f"{path} has no course.yml, so it is not a course folder")
        return path
    path = workspace.current()
    if path is None:
        raise SystemExit("There is no course folder yet. Start the page (python -m "
                         "courier) and import or make one.")
    return path


def _check(args) -> int:
    from . import changes, store
    from . import course as C
    root = _course(args)
    conn = store.connection(root)
    key = store.course_key(*conn) if conn else None
    ledger = store.load_ledger(root, key)
    try:
        course, units = changes.scan(root, store.load_state(root, key), ledger,
                                     changes.standing_publish(ledger))
    except C.CourseError as e:
        raise SystemExit(str(e))
    print(f"{course.title}  ({root})")
    print(f"sent to: {key or 'not connected to a Canvas course yet'}")
    words = {"same": "up to date", "changed": "CHANGED", "new": "not in Canvas yet",
             "untracked": "no record yet", "error": "CAN'T BE READ"}
    for u in units:
        print(f"  {words[u['status']]:<18} {u['title']}"
              + ("   (open to students)" if u["live"] else ""))
        for c in u["changed"]:
            print(f"      - {c['label']}" + (f": {c['what']}" if c["what"] else ""))
        if u["error"]:
            print(f"      {u['error']}")
        for note in u["warnings"]:
            print(f"      note: {note}")
    for note in course.notes:
        print(f"  note: {note}")
    return 0


def _send(args) -> int:
    from . import deploy, workspace
    if not args.all and not args.names:
        raise SystemExit("Say what to send: --all, or names such as week-1-reeds, "
                         "syllabus, loose, settings.")
    return deploy.send(_course(args), units=args.names, everything=args.all,
                       publish=args.publish, force=args.force, dry_run=args.dry_run,
                       remember=workspace.stay_signed_in())


def _sign_in(args) -> int:
    from . import deploy, workspace
    stay = workspace.stay_signed_in()
    deploy.check_connection(_course(args), remember=stay)
    if not stay:
        print("The connection works. This sign-in is not kept: the next command that "
              "talks to Canvas will ask again (python -m courier stay-signed-in on "
              "changes that).")
    return 0


def _stay(args) -> int:
    from . import canvas_session, workspace
    if args.state is None:
        print("Stay signed in: " + ("on" if workspace.stay_signed_in() else "off"))
        return 0
    on = args.state == "on"
    workspace.set_stay_signed_in(on)
    if on:
        print("From the next sign-in, your Canvas sign-in is kept in "
              f"{canvas_session.SESSION_FILE.name} in the tool's folder, until you sign "
              "out or turn this off. Treat that file like a password.")
    else:
        gone = canvas_session.forget_saved()
        print("Your Canvas sign-in is no longer kept between runs"
              + (": the saved copy is deleted." if gone else "."))
    return 0


def _connect(args) -> int:
    from . import store
    root = _course(args)
    try:
        base, course_id = store.connect(root, args.link, args.number)
    except ValueError as e:
        raise SystemExit(str(e))
    print(f"{root} is now connected to {base}/courses/{course_id}")
    print("Nothing has been sent. Next: python -m courier sign-in")
    return 0


def _import(args) -> int:
    from . import imscc, workspace
    src = Path(args.export).expanduser()
    try:
        about = imscc.inspect(src)
        dest = Path(args.to).expanduser() if args.to else workspace.free_folder(
            args.name or about.get("title") or src.stem)
        out = imscc.write_course(src, dest, include_files=not args.no_files)
    except imscc.ExportError as e:
        raise SystemExit(str(e))
    workspace.open_course(dest)
    print(f"Imported into {dest}")
    for note in out.get("notes") or []:
        print(f"  note: {note}")
    return 0


def _new(args) -> int:
    from . import workspace
    try:
        dest = workspace.new_from_sample(args.title)
    except ValueError as e:
        raise SystemExit(str(e))
    workspace.open_course(dest)
    print(f"A new course folder, copied from the sample: {dest}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m courier", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--course", metavar="FOLDER",
                    help="the course folder to work on (default: the one that is open)")
    sub = ap.add_subparsers(dest="cmd")

    g = sub.add_parser("gui", help="open the page (the default)")
    g.add_argument("--port", type=int, default=0)
    g.add_argument("--no-browser", action="store_true",
                   help="print the page's address instead of opening it")

    sub.add_parser("check", help="what has changed since the last send")

    s = sub.add_parser("send", help="send to Canvas")
    s.add_argument("names", nargs="*", help="module folder names, syllabus, loose, settings")
    s.add_argument("--all", action="store_true", help="the whole course")
    s.add_argument("--publish", action="store_true",
                   help="publish what is sent (otherwise new things arrive as drafts)")
    s.add_argument("--force", action="store_true",
                   help="also change what is already open to students")
    s.add_argument("--dry-run", action="store_true",
                   help="sign in to nothing and send nothing; say what would go")

    c = sub.add_parser("connect", help="say which Canvas course this folder is sent to")
    c.add_argument("link", help="the course's address, copied from the browser")
    c.add_argument("number", nargs="?", help="the course number, if the link has none")

    i = sub.add_parser("import", help="turn a Canvas export (.imscc) into a course folder")
    i.add_argument("export")
    i.add_argument("--name", help="what to call the new folder")
    i.add_argument("--to", metavar="FOLDER", help="exactly where to put it")
    i.add_argument("--no-files", action="store_true",
                   help="leave out the export's PDFs, pictures and videos")

    n = sub.add_parser("new", help="a new course folder, copied from the sample")
    n.add_argument("title")

    sub.add_parser("sign-in", help="sign in to Canvas and check the connection")
    sub.add_parser("sign-out", help="end the Canvas session and delete any saved copy")
    k = sub.add_parser("stay-signed-in",
                       help="keep the Canvas sign-in on this computer between runs, "
                            "or stop (alone: says which)")
    k.add_argument("state", nargs="?", choices=["on", "off"])

    args = ap.parse_args(argv)
    if args.cmd in (None, "gui"):
        from . import gui
        return gui.main((["--port", str(args.port)] if getattr(args, "port", 0) else [])
                        + (["--no-browser"] if getattr(args, "no_browser", False) else [])
                        + (["--course", args.course] if args.course else []))
    if args.cmd == "check":
        return _check(args)
    if args.cmd == "send":
        return _send(args)
    if args.cmd == "connect":
        return _connect(args)
    if args.cmd == "import":
        return _import(args)
    if args.cmd == "new":
        return _new(args)
    if args.cmd == "sign-in":
        return _sign_in(args)
    if args.cmd == "stay-signed-in":
        return _stay(args)
    from . import canvas_session
    canvas_session.sign_out()
    return 0


if __name__ == "__main__":
    sys.exit(main())
