# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "segno>=1.6", "zxing-cpp>=2.2", "pillow>=10"]
# ///
"""Build the short-link site from links.yml.

    uv run build.py          # writes _site/go/
    python3 -m http.server -d _site 8000   # preview at http://localhost:8000/go/

Every link becomes a tiny redirect page (no server needed), plus a QR code
(SVG + PNG) and a projector page. The build stops with a clear message if
links.yml has a mistake: a duplicate or badly formed slug, a target that is
not https, or a QR code that does not scan back to its own short link.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import segno
import yaml
import zxingcpp
from PIL import Image

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "links.yml"
OUT_PARENT = ROOT / "_site"

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)*$")
TERM = re.compile(r"^([fsuw])(\d{2})$")
RESERVED = {"qr", "show", "404", "index"}
SEASON = {"f": "Fall", "s": "Spring", "u": "Summer", "w": "Winter"}
SEASON_ORDER = {"w": 0, "s": 1, "u": 2, "f": 3}
LINK_FIELDS = {"title", "to", "hidden"}


class LinkError(Exception):
    pass


# ---------------------------------------------------------------- reading


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys (PyYAML keeps the last one silently)."""


def _no_duplicates(loader, node, deep=False):
    seen = {}
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise LinkError(
                f"links.yml line {key_node.start_mark.line + 1}: '{key}' appears twice "
                f"(first on line {seen[key] + 1}). Each slug can only be used once per term."
            )
        seen[key] = key_node.start_mark.line
    return loader.construct_mapping(node, deep=deep)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


@dataclass
class Link:
    course: str
    term: str
    slug: str
    title: str
    to: str
    hidden: bool


@dataclass
class Course:
    key: str
    title: str
    current: str
    terms: list[str]  # current first, then newest to oldest
    links: list[Link]


def term_label(code: str) -> str:
    m = TERM.match(code)
    return f"{SEASON[m.group(1)]} 20{m.group(2)}" if m else code


def term_sort_key(code: str):
    m = TERM.match(code)
    return (int(m.group(2)), SEASON_ORDER[m.group(1)]) if m else (-1, 0)


def load() -> tuple[str, list[Course]]:
    data = yaml.load(SOURCE.read_text(encoding="utf-8"), Loader=StrictLoader)
    if not isinstance(data, dict) or "base" not in data or "courses" not in data:
        raise LinkError("links.yml needs a 'base:' line and a 'courses:' section.")
    base = str(data["base"]).rstrip("/")
    if urlparse(base).scheme != "https":
        raise LinkError(f"base must start with https:// (got {base}).")

    courses = []
    for ckey, cdata in (data["courses"] or {}).items():
        ckey = str(ckey)
        where = f"course {ckey}"
        if not NAME.match(ckey) or ckey in RESERVED:
            raise LinkError(f"{where}: course codes are lowercase letters/digits/hyphens and not {sorted(RESERVED)}.")
        if not isinstance(cdata, dict) or not cdata.get("title") or not cdata.get("terms"):
            raise LinkError(f"{where}: needs 'title:', 'current:' and 'terms:'.")
        terms = cdata["terms"]
        current = str(cdata.get("current", ""))
        if current not in terms:
            raise LinkError(f"{where}: current: '{current}' is not one of its terms {list(terms)}.")
        for t in terms:
            if not TERM.match(str(t)):
                raise LinkError(f"{where}: term '{t}' should look like f26, s27 or u27.")
        order = [current] + sorted((str(t) for t in terms if str(t) != current), key=term_sort_key, reverse=True)

        links = []
        for tkey in order:
            for slug, ldata in (terms[tkey] or {}).items():
                slug = str(slug)
                lw = f"{where}, {tkey}, '{slug}'"
                if not SLUG.match(slug):
                    raise LinkError(f"{lw}: slugs use lowercase letters, digits and hyphens, with '/' for a sub-link.")
                if slug.split("/")[0] in terms:
                    raise LinkError(f"{lw}: a slug cannot start with a term code ({slug.split('/')[0]}).")
                if not isinstance(ldata, dict):
                    raise LinkError(f"{lw}: write it as {{ title: \"...\", to: \"https://...\" }}.")
                extra = set(ldata) - LINK_FIELDS
                if extra:
                    raise LinkError(f"{lw}: unknown field(s) {sorted(extra)}; allowed: {sorted(LINK_FIELDS)}.")
                to = str(ldata.get("to", "")).strip()
                u = urlparse(to)
                if u.scheme != "https" or not u.netloc or any(c.isspace() for c in to):
                    raise LinkError(f"{lw}: 'to' must be a full https:// address (got '{to}').")
                title = str(ldata.get("title", "")).strip()
                if not title:
                    raise LinkError(f"{lw}: needs a title.")
                hidden = ldata.get("hidden", False)
                if not isinstance(hidden, bool):
                    raise LinkError(f"{lw}: hidden must be true or false.")
                links.append(Link(ckey, tkey, slug, title, to, hidden))
        courses.append(Course(ckey, str(cdata["title"]), current, order, links))
    if not courses:
        raise LinkError("links.yml has no courses.")
    return base, courses


# ---------------------------------------------------------------- pages

STYLE = """
:root { --bg: #fbfbfa; --ink: #1c1b22; --muted: #55535f; --accent: #5b48e8; --line: #e2e0e7; color-scheme: light; }
@media (prefers-color-scheme: dark) { :root { --bg: #16151a; --ink: #ecebf0; --muted: #b3b0bd; --accent: #a497ff; --line: #2f2d37; color-scheme: dark; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 17px/1.55 "Helvetica Neue", Arial, sans-serif; padding: 48px 16px; }
main { max-width: 44rem; margin: 0 auto; }
h1 { font-size: 30px; line-height: 1.2; margin: 0 0 8px; text-wrap: balance; }
h2 { font-size: 20px; margin: 40px 0 8px; }
p { color: var(--muted); margin: 0 0 24px; }
a { color: var(--accent); }
ul { list-style: none; padding: 0; margin: 0; border-top: 1px solid var(--line); }
li { padding: 16px 0; border-bottom: 1px solid var(--line); display: flex; gap: 20px; align-items: center; }
li .text { flex: 1; min-width: 0; }
li .title { font-weight: 600; display: block; }
li .short { font-size: 20px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; color: var(--ink); text-decoration: none; }
li .short:hover { text-decoration: underline; }
li .more { color: var(--muted); font-size: 14px; margin: 4px 0 0; overflow-wrap: anywhere; }
li .qr { flex: none; display: block; width: 84px; height: 84px; background: #fff; border-radius: 6px; padding: 4px; }
li .qr img { width: 100%; height: 100%; display: block; }
"""

SHOW_STYLE = """
* { box-sizing: border-box; }
html, body { height: 100%; }
body { margin: 0; background: #fff; color: #1c1b22; font: 18px/1.4 "Helvetica Neue", Arial, sans-serif;
       display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3vh; padding: 4vh 4vw; text-align: center; }
h1 { font-size: clamp(24px, 4vh, 44px); margin: 0; font-weight: 600; text-wrap: balance; }
img { width: min(62vh, 80vw); height: auto; image-rendering: pixelated; }
.url { font-size: clamp(28px, 6vh, 72px); font-weight: 700; letter-spacing: 0.01em; overflow-wrap: anywhere; }
.url .host { color: #55535f; font-weight: 400; }
p { margin: 0; color: #55535f; }
a { color: #5b48e8; }
"""


def page(title: str, body: str, style: str = STYLE, extra_head: str = "") -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta name="robots" content="noindex">\n<title>{html.escape(title)}</title>\n'
        f"{extra_head}<style>{style}</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n"
    )


def js_string(s: str) -> str:
    return json.dumps(s).replace("</", "<\\/")


def redirect_page(link: Link) -> str:
    to_attr = html.escape(link.to, quote=True)
    head = (
        f'<meta http-equiv="refresh" content="0; url={to_attr}">\n'
        f'<link rel="canonical" href="{to_attr}">\n'
        f"<script>location.replace({js_string(link.to)});</script>\n"
    )
    body = f'<main><p>Taking you to <a href="{to_attr}">{html.escape(link.title)}</a>.</p></main>'
    return page(link.title, body, extra_head=head)


def display_url(url: str) -> str:
    return url.split("://", 1)[1]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- QR


def make_qr(url: str, svg_path: Path, png_path: Path) -> None:
    qr = segno.make(url, error="m", micro=False)
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    qr.save(svg_path, kind="svg", scale=10, border=4, dark="#000", light="#fff", xmldecl=False)
    qr.save(png_path, kind="png", scale=20, border=4, dark="#000", light="#fff")
    decoded = [r.text for r in zxingcpp.read_barcodes(Image.open(png_path))]
    if decoded != [url]:
        raise LinkError(f"QR code for {url} scanned back as {decoded}; not publishing it.")


# ---------------------------------------------------------------- build


def build() -> Path:
    base, courses = load()
    base_path = urlparse(base).path.rstrip("/")  # "/go"
    out = OUT_PARENT / base_path.strip("/") if base_path else OUT_PARENT
    if OUT_PARENT.exists():
        shutil.rmtree(OUT_PARENT)
    out.mkdir(parents=True)
    write(out / ".nojekyll", "")

    valid_paths: list[str] = [f"{base_path}/"]
    course_rows = []
    total = 0

    for c in courses:
        valid_paths.append(f"{base_path}/{c.key}/")
        # Short links: each slug resolves to the current term, else the newest term that has it.
        short: dict[str, Link] = {}
        for link in c.links:  # already ordered current-first, then newest-first
            short.setdefault(link.slug, link)

        for link in c.links:
            write(out / c.key / link.term / link.slug / "index.html", redirect_page(link))
            valid_paths.append(f"{base_path}/{c.key}/{link.term}/{link.slug}/")
        for slug, link in short.items():
            write(out / c.key / slug / "index.html", redirect_page(link))
            valid_paths.append(f"{base_path}/{c.key}/{slug}/")

        # QR codes and projector pages, for the short address of every current link.
        rows = []
        for slug, link in sorted(short.items()):
            short_url = f"{base}/{c.key}/{slug}"
            perm_url = f"{base}/{c.key}/{link.term}/{slug}"
            qr_svg = out / "qr" / c.key / f"{slug}.svg"
            qr_png = out / "qr" / c.key / f"{slug}.png"
            make_qr(short_url, qr_svg, qr_png)
            qr_web = f"{base_path}/qr/{c.key}/{slug}"
            show_web = f"{base_path}/show/{c.key}/{slug}/"
            host, _, path = display_url(short_url).partition("/")
            show_body = (
                f"<h1>{html.escape(link.title)}</h1>\n"
                f'<img src="{qr_web}.svg" alt="QR code for {html.escape(display_url(short_url))}">\n'
                f'<div class="url"><span class="host">{html.escape(host)}/</span>{html.escape(path)}</div>\n'
                f'<p><a href="{base_path}/{c.key}/">All {html.escape(c.title)} links</a></p>'
            )
            write(out / "show" / c.key / slug / "index.html", page(f"{link.title} · {display_url(short_url)}", show_body, SHOW_STYLE))
            valid_paths.append(show_web)
            total += 1
            if link.hidden:
                continue
            older = "" if link.term == c.current else f" (from {term_label(link.term)})"
            rows.append(
                "<li>"
                f'<a class="qr" href="{show_web}" title="Show big for the projector"><img src="{qr_web}.svg" alt="QR code"></a>'
                '<div class="text">'
                f'<span class="title">{html.escape(link.title)}{html.escape(older)}</span>'
                f'<a class="short" href="{base_path}/{c.key}/{slug}/">{html.escape(display_url(short_url))}</a>'
                f'<p class="more">Permanent: {html.escape(display_url(perm_url))} · '
                f'QR: <a href="{qr_web}.svg" download>SVG</a> · <a href="{qr_web}.png" download>PNG</a> · '
                f'<a href="{show_web}">projector</a></p>'
                "</div></li>"
            )

        current_label = term_label(c.current)
        body = (
            f"<main>\n<h1>{html.escape(c.title)}</h1>\n"
            f"<p>Short links for {html.escape(current_label)}. Click a QR code to show it full screen.</p>\n"
            f"<ul>\n{''.join(rows) or '<li>No links yet.</li>'}\n</ul>\n"
        )
        others = [t for t in c.terms if t != c.current]
        if others:
            body += "<h2>Earlier terms</h2>\n<p>" + " · ".join(
                f'<a href="{base_path}/{c.key}/{t}/">{term_label(t)}</a>' for t in others
            ) + "</p>\n"
        body += f'<p><a href="{base_path}/">All courses</a></p>\n</main>'
        write(out / c.key / "index.html", page(f"{c.title} links", body))

        # One page per term, listing that term's permanent links.
        for t in c.terms:
            items = "".join(
                f'<li><div class="text"><span class="title">{html.escape(l.title)}</span>'
                f'<a class="short" href="{base_path}/{c.key}/{t}/{l.slug}/">{html.escape(display_url(f"{base}/{c.key}/{t}/{l.slug}"))}</a></div></li>'
                for l in c.links if l.term == t and not l.hidden
            )
            tbody = (
                f"<main>\n<h1>{html.escape(c.title)}, {term_label(t)}</h1>\n<p>Permanent links for this term.</p>\n"
                f"<ul>\n{items or '<li>No links.</li>'}\n</ul>\n"
                f'<p><a href="{base_path}/{c.key}/">Current {html.escape(c.title)} links</a></p>\n</main>'
            )
            write(out / c.key / t / "index.html", page(f"{c.title}, {term_label(t)} links", tbody))
            valid_paths.append(f"{base_path}/{c.key}/{t}/")

        course_rows.append(
            f'<li><div class="text"><a class="short" href="{base_path}/{c.key}/">{html.escape(c.title)}</a>'
            f'<p class="more">{html.escape(display_url(base))}/{c.key}/… · {term_label(c.current)}</p></div></li>'
        )

    write(out / "index.html", page("Course links", (
        "<main>\n<h1>Course links</h1>\n<p>Short links for Dr. Yaghoobian's computer science classes at Muhlenberg College.</p>\n"
        f"<ul>\n{''.join(course_rows)}\n</ul>\n</main>"
    )))

    # 404: retry in lowercase (and without stray trailing punctuation); otherwise point to the course page.
    known_courses = {c.key: c.title for c in courses}
    not_found = page("Link not found", (
        '<main>\n<h1>That short link does not exist</h1>\n'
        '<p id="msg">Check the spelling, or pick from the list of links.</p>\n'
        f'<p><a id="back" href="{base_path}/">All course links</a></p>\n</main>\n'
        "<script>\n"
        f"var BASE = {js_string(base_path)};\n"
        f"var VALID = new Set({json.dumps(sorted(set(valid_paths)))});\n"
        f"var COURSES = {json.dumps(known_courses)};\n"
        "var p = location.pathname;\n"
        "try { p = decodeURIComponent(p); } catch (e) {}\n"
        "var fixed = p.toLowerCase().replace(/[^a-z0-9\\/-]+/g, '').replace(/\\/+/g, '/').replace(/[-\\/]+$/, '') + '/';\n"
        "if (VALID.has(fixed) && fixed !== location.pathname) {\n"
        "  location.replace(fixed);\n"
        "} else {\n"
        "  var parts = fixed.slice(BASE.length).split('/').filter(Boolean);\n"
        "  if (parts.length && COURSES[parts[0]]) {\n"
        "    var a = document.getElementById('back');\n"
        "    a.href = BASE + '/' + parts[0] + '/';\n"
        "    a.textContent = 'All ' + COURSES[parts[0]] + ' links';\n"
        "  }\n"
        "}\n"
        "</script>"
    ))
    write(out / "404.html", not_found)

    print(f"Built {total} short links across {len(courses)} course(s) into {out.relative_to(ROOT)}/")
    for c in courses:
        print(f"  {base}/{c.key}/  ({term_label(c.current)})")
    return out


if __name__ == "__main__":
    try:
        build()
    except LinkError as e:
        print(f"\nlinks.yml problem: {e}\n", file=sys.stderr)
        sys.exit(1)
    except yaml.YAMLError as e:
        print(f"\nlinks.yml is not valid YAML:\n{e}\n", file=sys.stderr)
        sys.exit(1)
