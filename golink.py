# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6"]
# ///
"""golink: add a short link from the terminal and publish it.

    golink quiz https://example.org/quiz          # course 330 (the only/default course), current term
    golink 330/quiz https://example.org/quiz      # name the course
    golink quiz                                   # uses the https:// address on your clipboard
    golink quiz https://... -t "Quiz 3 review"    # set the title (otherwise read from the page)
    golink quiz https://... --update              # repoint an existing link
    golink list [330]                             # show links
    golink quiz https://... --no-push             # change links.yml locally only

It adds one line to links.yml, checks it with build.py, commits, pushes and
copies the short link to your clipboard. The site is live about a minute later.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import NoReturn

import yaml

REPO = Path(os.environ.get("GOLINK_REPO", Path(__file__).resolve().parent))
LINKS = REPO / "links.yml"
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)*$")
AUTHOR = ["-c", "user.name=Hamed Yaghoobian", "-c", "user.email=27808026+hamedyaghoobian@users.noreply.github.com"]


def die(msg: str) -> NoReturn:
    print(f"golink: {msg}", file=sys.stderr)
    sys.exit(1)


def run(*cmd: str, check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=REPO, text=True, capture_output=True)
    if check and r.returncode != 0:
        die(f"{' '.join(cmd[:3])} failed:\n{(r.stderr or r.stdout).strip()}")
    return r


def load() -> dict:
    return yaml.safe_load(LINKS.read_text(encoding="utf-8"))


def clipboard_get() -> str:
    try:
        return subprocess.run(["pbpaste"], text=True, capture_output=True).stdout.strip()
    except FileNotFoundError:
        return ""


def clipboard_set(text: str) -> bool:
    try:
        subprocess.run(["pbcopy"], input=text, text=True, check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def page_title(url: str) -> str | None:
    """Read <title> from the page, if it is HTML and answers within 5 s."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "golink"})
        with urllib.request.urlopen(req, timeout=5) as r:
            if "html" not in r.headers.get("Content-Type", ""):
                return None
            text = r.read(200_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    except Exception:
        return None
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    if not m:
        return None
    t = " ".join(html.unescape(m.group(1)).split())
    return t[:120] or None


def default_title(slug: str) -> str:
    return slug.replace("/", ": ").replace("-", " ").capitalize()


def insert_line(text: str, course: str, term: str, line: str) -> str:
    """Put `line` after the last link of course/term, keeping every comment and space in links.yml."""
    lines = text.split("\n")
    course_re = re.compile(rf'^  ["\']?{re.escape(course)}["\']?:\s*$')
    ci = next((i for i, l in enumerate(lines) if course_re.match(l)), None)
    if ci is None:
        die(f"could not find course {course} in links.yml")
    term_re = re.compile(rf"^      {re.escape(term)}:\s*(\{{\}})?\s*$")
    ti = None
    for i in range(ci + 1, len(lines)):
        l = lines[i]
        if l.strip() and not l.startswith("   ") and not l.lstrip().startswith("#"):
            break  # next course
        if term_re.match(l):
            ti = i
            break
    if ti is None:
        die(f"could not find term {term} under course {course} in links.yml")
    lines[ti] = f"      {term}:"  # drop an empty "{}" if there was one
    last = ti
    for i in range(ti + 1, len(lines)):
        l = lines[i]
        if not l.strip() or l.lstrip().startswith("#"):
            continue
        if len(l) - len(l.lstrip()) >= 8:
            last = i
        else:
            break
    lines.insert(last + 1, line)
    return "\n".join(lines)


def replace_line(text: str, course: str, term: str, slug: str, line: str) -> str:
    """Swap the existing line for slug in course/term."""
    data_lines = text.split("\n")
    key = re.compile(rf"^\s{{8,}}{re.escape(slug)}:\s")
    course_re = re.compile(rf'^  ["\']?{re.escape(course)}["\']?:\s*$')
    in_course = in_term = False
    for i, l in enumerate(data_lines):
        if course_re.match(l):
            in_course, in_term = True, False
            continue
        if in_course and l.strip() and not l.startswith("   ") and not l.lstrip().startswith("#"):
            in_course = False
        if in_course and re.match(r"^      \S+:", l):
            in_term = l.strip().startswith(f"{term}:")
            continue
        if in_course and in_term and key.match(l):
            data_lines[i] = line
            return "\n".join(data_lines)
    die(f"could not find {slug} in {course}/{term}")
    return text


def cmd_list(args) -> None:
    data = load()
    base = data["base"].rstrip("/")
    for ckey, c in data["courses"].items():
        ckey = str(ckey)
        if args.course and ckey != args.course:
            continue
        cur = str(c["current"])
        print(f"{c['title']}  ({cur})")
        for slug, l in (c["terms"].get(cur) or {}).items():
            print(f"  {base.split('://')[1]}/{ckey}/{slug:<16} {l['to']}")


def cmd_add(args) -> None:
    data = load()
    courses = {str(k): v for k, v in data["courses"].items()}
    base = data["base"].rstrip("/")

    target = args.slug.strip().strip("/").lower()
    first = target.split("/")[0]
    if "/" in target and first in courses:
        course, slug = target.split("/", 1)
    elif "/" in target and first.isdigit():
        die(f"no course {first} in links.yml (have: {', '.join(courses)})")
    elif args.course:
        course, slug = args.course, target
    elif len(courses) == 1:
        course, slug = next(iter(courses)), target
    else:
        die(f"which course? write it as <course>/{target}, e.g. {next(iter(courses))}/{target}")
    if course not in courses:
        die(f"no course {course} in links.yml (have: {', '.join(courses)})")
    if not SLUG.match(slug):
        die(f"'{slug}' is not a valid slug: lowercase letters, digits and hyphens, '/' for a sub-link")

    url = (args.url or clipboard_get()).strip()
    if not url.startswith("https://") or any(c.isspace() for c in url):
        die("give an https:// address (or copy one to the clipboard first)")

    c = courses[course]
    term = args.term or str(c["current"])
    if term not in c["terms"]:
        die(f"course {course} has no term {term}; add it to links.yml first")
    existing = (c["terms"][term] or {}).get(slug)
    if existing and not args.update:
        die(f"{course}/{slug} already points to {existing['to']}\n        use --update to repoint it")

    title = args.title or (existing or {}).get("title") or page_title(url) or default_title(slug)
    fields = f"title: {json.dumps(title, ensure_ascii=False)}, to: {json.dumps(url)}"
    if args.hidden or (existing or {}).get("hidden"):
        fields += ", hidden: true"
    line = f"        {slug + ':':<14}{{ {fields} }}"

    if not args.no_push:
        if run("git", "status", "--porcelain", "links.yml").stdout.strip():
            die("links.yml has uncommitted changes; commit or discard them first")
        run("git", "pull", "--rebase", "--quiet")

    original = LINKS.read_text(encoding="utf-8")
    text = LINKS.read_text(encoding="utf-8")
    text = replace_line(text, course, term, slug, line) if existing else insert_line(text, course, term, line)
    LINKS.write_text(text, encoding="utf-8")

    check = run("uv", "run", "--quiet", "build.py", check=False)
    if check.returncode != 0:
        LINKS.write_text(original, encoding="utf-8")
        die(f"build failed, links.yml left unchanged:\n{check.stderr.strip()}")

    short = f"{base}/{course}/{slug}"
    if args.no_push:
        print(f"Added to links.yml (not pushed): {short} -> {url}")
    else:
        verb = "Repoint" if existing else "Add"
        run("git", *AUTHOR, "commit", "--quiet", "-m", f"{verb} {course}/{slug} -> {url}", "links.yml")
        run("git", "push", "--quiet")
        print(f"{'Updated' if existing else 'Added'}: {short}")
        print(f"  -> {url}")
        print(f"  title: {title}")
        print("  live in about a minute")
    copied = clipboard_set(short)
    print(f"  QR: {base}/qr/{course}/{slug}.svg   projector: {base}/show/{course}/{slug}/")
    if copied:
        print("  (short link copied to clipboard)")


def main() -> None:
    argv = sys.argv[1:]
    if argv and argv[0] == "list":
        p = argparse.ArgumentParser(prog="golink list")
        p.add_argument("course", nargs="?")
        cmd_list(p.parse_args(argv[1:]))
        return
    p = argparse.ArgumentParser(prog="golink", description="Add a short link and publish it.",
                                epilog="Also: golink list [course]")
    p.add_argument("slug", help="short name, e.g. quiz, wire/board, or 330/quiz")
    p.add_argument("url", nargs="?", help="https:// target (default: the clipboard)")
    p.add_argument("-t", "--title", help="title on the course page (default: the page's own title)")
    p.add_argument("-c", "--course", help="course code, e.g. 330")
    p.add_argument("--term", help="term code (default: the course's current term)")
    p.add_argument("--update", action="store_true", help="repoint a link that already exists")
    p.add_argument("--hidden", action="store_true", help="keep it off the course page")
    p.add_argument("--no-push", action="store_true", help="only edit links.yml")
    if not argv:
        p.print_help()
        return
    cmd_add(p.parse_args(argv))


if __name__ == "__main__":
    main()
