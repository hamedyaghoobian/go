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
#
# Pages wear the faceplate of hamedyaghoobian.com: its stylesheet, fonts, plate
# and keys come from the live site (faceplate/*.html). GO_STYLE adds only what
# the site has no component for (the QR tile and the projector view), and uses
# the site's colour tokens, never its own hex values.

FACEPLATE = ROOT / "faceplate"

GO_STYLE = """
.go-row > .fp-row__head { grid-template-columns: var(--go-n, 52px) minmax(0, 1fr) auto 18px; }
.go-row__body { display: grid; grid-template-columns: 196px minmax(0, 1fr); gap: 28px; align-items: start; }
.go-qr { padding: 26px 12px 12px; }
.go-qr a { display: block; background: #fff; border-radius: var(--radius); padding: 8px; }
.go-qr img { display: block; width: 100%; height: auto; image-rendering: pixelated; }
.go-row__t-url { font: 500 0.95rem/1.3 var(--mono); overflow-wrap: anywhere; }
.go-acts { display: flex; flex-wrap: wrap; gap: 10px; margin: 0; }
.go-btn { display: inline-flex; align-items: center; gap: 8px; border: var(--stroke) solid var(--ink); border-radius: var(--radius);
          padding: 8px 12px; text-decoration: none; font: 500 0.75rem/1 var(--mono); }
.go-btn:hover, .go-btn:focus-visible { background: var(--hand); color: var(--on-hand); border-color: var(--hand); }
.go-intro { max-width: 560px; font-size: 1.02rem; margin: 0 0 2.2rem; }
.go-terms { margin-top: 2.4rem; }
.go-spec dd { overflow-wrap: anywhere; }
@media (max-width: 640px) { .go-row__body { grid-template-columns: minmax(0, 1fr); } .go-qr { max-width: 220px; }
  .go-row > .fp-row__head { grid-template-columns: minmax(0, 1fr) auto 18px; row-gap: 2px; }
  .go-row > .fp-row__head .fp-row__n { grid-column: 1 / -1; } }
"""

SHOW_STYLE = """
body.fp.go-show { min-height: 100vh; display: flex; flex-direction: column; }
.go-stage { flex: 1; display: grid; grid-template-columns: minmax(0, auto) minmax(0, 1fr); gap: clamp(24px, 5vw, 72px);
            align-items: center; max-width: var(--plate); width: 100%; margin: 0 auto; padding: 4vh var(--gutter); }
.go-stage .go-qr { padding: 34px 16px 16px; }
.go-stage .go-qr a { padding: 12px; }
.go-stage .go-qr img { width: min(64vh, 42vw); }
.go-stage .fp-head__n { margin: 0 0 14px; }
.go-stage .fp-title { font-size: clamp(2.2rem, 5.4vw, 4.6rem); margin: 0 0 clamp(20px, 4vh, 40px); }
.go-url { margin: 0; font: 800 clamp(1.4rem, 3.4vw, 3.2rem)/1.05 var(--sans); letter-spacing: -0.035em; }
.go-url span, .go-url b { white-space: nowrap; font-weight: inherit; }
.go-url span { color: var(--ink-soft); font-weight: 500; }
.go-back { margin: clamp(20px, 4vh, 40px) 0 0; }
@media (max-aspect-ratio: 1/1) { .go-stage { grid-template-columns: minmax(0, 1fr); justify-items: center; text-align: center; }
                                 .go-stage .go-qr img { width: min(70vw, 50vh); } }
"""

STUB_STYLE = """
:root { color-scheme: light dark; }
body { margin: 0; padding: 48px 24px; background: #E8EAF2; color: #2B3BD1; font: 400 1rem/1.5 "Libre Franklin", "Helvetica Neue", Arial, sans-serif; }
a { color: inherit; }
@media (prefers-color-scheme: dark) { body { background: #1F2A9E; color: #E8EAF2; } }
"""


def _part(name: str) -> str:
    return (FACEPLATE / name).read_text(encoding="utf-8")


def e(s: str) -> str:
    return html.escape(s, quote=True)


def fp_page(title: str, crumb: list[tuple[str, str]], up: str, main: str, *, depth: int = 2,
            style: str = GO_STYLE, plate: bool = True, body_class: str = "") -> str:
    """A page in the faceplate. crumb is [(label, href)], the last one is this page."""
    crumb_html = '<a href="/">hamed yaghoobian</a>' + "".join(
        f'<span class="fp-crumb__sep">/</span><a href="{e(h)}"{" aria-current=page" if i == len(crumb) - 1 else ""}>{e(t)}</a>'
        for i, (t, h) in enumerate(crumb)
    )
    header = _part("header.html").replace("{{CRUMB}}", crumb_html).replace("{{UP}}", e(up)) if plate else ""
    footer = _part("footer.html") if plate else ""
    main_html = f'<main class="fp-main" id="content" aria-label="Content" tabindex="-1">\n{main}\n</main>' if plate else main
    if not plate:  # the projector page still paints in the visitor's theme, without the plate
        header = _part("header.html").split("</script>", 1)[0] + "</script>"
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta name="robots" content="noindex">\n<title>{e(title)}</title>\n'
        f"{_part('head.html')}<style>{style}</style>\n</head>\n"
        f'<body class="fp fp-depth-{depth} fp-sec-1 {body_class}">\n{header}\n{main_html}\n{footer}\n</body>\n</html>\n'
    )


def n_width(codes: list[str]) -> str:
    """Style that sizes the row-number column to the longest code, so titles line up."""
    n = max((len(c) for c in codes), default=4)
    return f"<style>.fp-index {{ --go-n: calc({n} * 0.43rem + 6px); }}</style>\n"


def js_string(s: str) -> str:
    return json.dumps(s).replace("</", "<\\/")


def redirect_page(link: Link) -> str:
    """Kept tiny on purpose: it is on screen for a blink before the browser moves on."""
    to_attr = e(link.to)
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta name="robots" content="noindex">\n<title>{e(link.title)}</title>\n'
        f'<meta http-equiv="refresh" content="0; url={to_attr}">\n'
        f'<link rel="canonical" href="{to_attr}">\n'
        f"<script>location.replace({js_string(link.to)});</script>\n"
        f"<style>{STUB_STYLE}</style>\n</head>\n"
        f'<body><p>Taking you to <a href="{to_attr}">{e(link.title)}</a>.</p></body>\n</html>\n'
    )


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
    host_go = display_url(base)  # "hamedyaghoobian.com/go"
    out = OUT_PARENT / base_path.strip("/") if base_path else OUT_PARENT
    if OUT_PARENT.exists():
        shutil.rmtree(OUT_PARENT)
    out.mkdir(parents=True)
    write(out / ".nojekyll", "")

    valid_paths: list[str] = [f"{base_path}/"]
    course_rows = []
    total = 0
    go_crumb = ("go", f"{base_path}/")

    for c in courses:
        course_href = f"{base_path}/{c.key}/"
        course_crumb = (c.title.lower(), course_href)
        valid_paths.append(course_href)
        short: dict[str, Link] = {}
        for link in c.links:  # current term first, then newest to oldest
            short.setdefault(link.slug, link)

        for link in c.links:
            write(out / c.key / link.term / link.slug / "index.html", redirect_page(link))
            valid_paths.append(f"{base_path}/{c.key}/{link.term}/{link.slug}/")
        for slug, link in short.items():
            write(out / c.key / slug / "index.html", redirect_page(link))
            valid_paths.append(f"{base_path}/{c.key}/{slug}/")

        rows = []
        visible = 0
        for slug, link in short.items():
            short_url = f"{base}/{c.key}/{slug}"
            perm_url = f"{base}/{c.key}/{link.term}/{slug}"
            make_qr(short_url, out / "qr" / c.key / f"{slug}.svg", out / "qr" / c.key / f"{slug}.png")
            qr_web = f"{base_path}/qr/{c.key}/{slug}"
            show_web = f"{base_path}/show/{c.key}/{slug}/"
            short_web = f"{base_path}/{c.key}/{slug}/"
            code = f"{c.key}/{slug}"

            qr_panel = (
                f'<div class="fp-panel go-qr"><span class="fp-panel__tl">scan</span><span class="fp-panel__tr">{e(code)}</span>'
                f'<a href="{show_web}" title="show it big"><img src="{qr_web}.svg" alt="QR code for {e(display_url(short_url))}"></a></div>'
            )
            show_main = (
                '<div class="go-stage">\n'
                f"{qr_panel}\n<div>\n"
                f'<p class="fp-head__n">go / {e(code)}</p>\n'
                f'<h1 class="fp-title">{e(link.title)}</h1>\n'
                f'<p class="go-url"><span>{e(host_go)}/</span><wbr><b>{e(code)}</b></p>\n'
                f'<p class="go-back fp-label"><a href="{course_href}"><span class="fp-k">esc</span> all {e(c.title.lower())} links</a></p>\n'
                "</div>\n</div>\n"
                f"<script>document.addEventListener('keydown',function(ev){{if(ev.key==='Escape')location.href={js_string(course_href)};}});</script>"
            )
            write(out / "show" / c.key / slug / "index.html",
                  fp_page(f"{link.title} · {display_url(short_url)}", [], course_href, show_main,
                          style=SHOW_STYLE, plate=False, body_class="go-show"))
            valid_paths.append(show_web)
            total += 1
            if link.hidden:
                continue
            visible += 1
            older = "" if link.term == c.current else f"from {term_label(link.term).lower()}"
            rows.append(
                f'<details class="fp-row go-row" data-fp-part id="{e(slug.replace("/", "-"))}">\n'
                '<summary class="fp-row__head">'
                f'<span class="fp-row__n">{e(code)}</span>'
                f'<span class="fp-row__t">{e(link.title)}</span>'
                f'<span class="fp-row__m">{e(older)}</span>'
                '<span class="fp-row__x" aria-hidden="true">+</span></summary>\n'
                '<div class="fp-row__body"><div class="go-row__body">\n'
                f"{qr_panel}\n<div>\n"
                '<dl class="fp-spec go-spec">'
                f'<dt>type</dt><dd><a href="{short_web}">{e(display_url(short_url))}</a></dd>'
                f'<dt>permanent</dt><dd><a href="{base_path}/{c.key}/{link.term}/{slug}/">{e(display_url(perm_url))}</a></dd>'
                f'<dt>goes to</dt><dd><a href="{e(link.to)}">{e(display_url(link.to))}</a></dd>'
                f'<dt>qr</dt><dd><a href="{qr_web}.svg" download>svg</a> · <a href="{qr_web}.png" download>png</a></dd>'
                "</dl>\n"
                f'<p class="go-acts"><a class="go-btn" href="{show_web}">projector <span aria-hidden="true">↗</span></a>'
                f'<a class="go-btn" href="{short_web}">open <span aria-hidden="true">↗</span></a></p>\n'
                "</div></div></div>\n</details>"
            )

        others = [t for t in c.terms if t != c.current]
        terms_html = ""
        if others:
            terms_html = '<dl class="fp-spec go-terms"><dt>earlier terms</dt><dd>' + " · ".join(
                f'<a href="{base_path}/{c.key}/{t}/">{term_label(t).lower()}</a>' for t in others
            ) + "</dd></dl>"
        main = (
            '<article class="fp-page fp-page--wide">\n'
            '<header class="fp-head fp-head--d2">'
            f'<p class="fp-head__n" aria-hidden="true">go / {e(c.key)}</p>'
            f'<h1 class="fp-title">{e(c.title)}</h1>'
            f'<p class="fp-dek">Short links for {e(term_label(c.current))}. Type one, scan its code, or open it big on the projector.</p>'
            "</header>\n<div class=\"fp-body\">\n"
            f'<p class="fp-label fp-keyhint go-legend"><span class="fp-k">j</span><span class="fp-k">k</span>step · <span class="fp-k">enter</span>open · or click a row</p>\n'
            + n_width([f"{c.key}/{x}" for x, l in short.items() if not l.hidden])
            + f'<div class="fp-index">\n{"".join(rows) or "<p>No links yet.</p>"}\n</div>\n{terms_html}\n'
            "</div>\n</article>"
        )
        write(out / c.key / "index.html", fp_page(f"{c.title} · short links", [go_crumb, course_crumb], f"{base_path}/", main))

        for t in c.terms:
            tlinks = [l for l in c.links if l.term == t and not l.hidden]
            trows = "".join(
                f'<details class="fp-row go-row" data-fp-part><summary class="fp-row__head">'
                f'<span class="fp-row__n">{e(c.key)}/{e(t)}/{e(l.slug)}</span><span class="fp-row__t">{e(l.title)}</span>'
                '<span class="fp-row__m"></span><span class="fp-row__x" aria-hidden="true">+</span></summary>'
                '<div class="fp-row__body"><dl class="fp-spec go-spec">'
                f'<dt>type</dt><dd><a href="{base_path}/{c.key}/{t}/{l.slug}/">{e(host_go)}/{e(c.key)}/{e(t)}/{e(l.slug)}</a></dd>'
                f'<dt>goes to</dt><dd><a href="{e(l.to)}">{e(display_url(l.to))}</a></dd></dl></div></details>'
                for l in tlinks
            )
            tmain = (
                '<article class="fp-page fp-page--wide">\n<header class="fp-head fp-head--d2">'
                f'<p class="fp-head__n" aria-hidden="true">go / {e(c.key)} / {e(t)}</p>'
                f'<h1 class="fp-title">{e(c.title)}, {e(term_label(t))}</h1>'
                '<p class="fp-dek">Permanent links for this term. They never move, so old handouts keep working.</p>'
                f'</header>\n<div class="fp-body">{n_width([f"{c.key}/{t}/{l.slug}" for l in tlinks])}<div class="fp-index">{trows or "<p>No links.</p>"}</div></div>\n</article>'
            )
            write(out / c.key / t / "index.html",
                  fp_page(f"{c.title}, {term_label(t)} · short links",
                          [go_crumb, course_crumb, (t, f"{base_path}/{c.key}/{t}/")], course_href, tmain))
            valid_paths.append(f"{base_path}/{c.key}/{t}/")

        course_rows.append(
            f'<details class="fp-row go-row" data-fp-part><summary class="fp-row__head">'
            f'<span class="fp-row__n">{e(c.key)}</span><span class="fp-row__t">{e(c.title)}</span>'
            f'<span class="fp-row__m">{e(term_label(c.current).lower())} · {visible} links</span>'
            '<span class="fp-row__x" aria-hidden="true">+</span></summary>'
            '<div class="fp-row__body"><dl class="fp-spec go-spec">'
            f'<dt>type</dt><dd><a href="{course_href}">{e(host_go)}/{e(c.key)}/</a></dd></dl>'
            f'<p class="go-acts"><a class="go-btn" href="{course_href}">all links <span aria-hidden="true">→</span></a></p>'
            "</div></details>"
        )

    root_main = (
        '<article class="fp-page fp-page--wide">\n<header class="fp-head fp-head--d1">'
        '<p class="fp-head__n" aria-hidden="true">go</p><h1 class="fp-title">short links</h1>'
        '<p class="fp-dek">Short links for computer science classes at Muhlenberg College, easy to type from a slide or a whiteboard.</p>'
        f'</header>\n<div class="fp-body"><div class="fp-index">{"".join(course_rows)}</div></div>\n</article>'
    )
    write(out / "index.html", fp_page("Short links", [go_crumb], "/", root_main, depth=1))

    # 404: retry in lowercase (and without stray trailing punctuation); otherwise point to the course page.
    known_courses = {c.key: c.title for c in courses}
    nf_main = (
        '<section class="fp-404" aria-labelledby="go-404-t">\n'
        '<p class="fp-label fp-404__n">404</p>\n'
        '<h1 id="go-404-t" class="fp-title">no such link</h1>\n'
        '<p>Check the spelling, or pick from the list.</p>\n'
        f'<p class="go-acts"><a class="go-btn" id="back" href="{base_path}/">all short links <span aria-hidden="true">→</span></a></p>\n'
        "</section>\n"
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
        "    a.firstChild.textContent = 'all ' + COURSES[parts[0]].toLowerCase() + ' links ';\n"
        "  }\n"
        "}\n"
        "</script>"
    )
    write(out / "404.html", fp_page("Link not found", [go_crumb], f"{base_path}/", nf_main))

    print(f"Built {total} short links across {len(courses)} course(s) into {out.relative_to(ROOT)}/")
    for c in courses:
        print(f"  {base}/{c.key}/  ({term_label(c.current)})")
    return out


if __name__ == "__main__":
    try:
        build()
    except LinkError as err:
        print(f"\nlinks.yml problem: {err}\n", file=sys.stderr)
        sys.exit(1)
    except yaml.YAMLError as err:
        print(f"\nlinks.yml is not valid YAML:\n{err}\n", file=sys.stderr)
        sys.exit(1)
