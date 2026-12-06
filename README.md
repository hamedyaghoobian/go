# go: short links for my CS classes

Short, easy-to-type links for slides, handouts, Canvas, the whiteboard and the projector:

```
hamedyaghoobian.com/go/330/wire   →   https://muhlenberg-cs.github.io/csi330-f26/wire-it-by-hand/
```

- Every course's links: `hamedyaghoobian.com/go/330/`. Each link has a QR code and a full-screen projector view.
- All courses: `hamedyaghoobian.com/go/`.

The whole site is generated from one file, [`links.yml`](links.yml).

## Quick way: `golink` in the terminal

```bash
golink quiz https://example.org/quiz-3
```

That one command does everything:
- adds the line to `links.yml` under the course's current term;
- checks it with the build;
- commits and pushes;
- copies `hamedyaghoobian.com/go/330/quiz` to your clipboard.

The link is live about a minute later.

| command | what it does |
|---|---|
| `golink quiz` | Uses the https:// address on your clipboard: copy the URL in the browser, then run this. |
| `golink 330/quiz https://…` | Names the course. Needed once there is more than one course. |
| `golink quiz https://… -t "Quiz 3 review"` | Sets the title. Otherwise golink reads it from the page. |
| `golink quiz https://… --update` | Repoints an existing link. Same short link, same QR code. |
| `golink quiz https://… --hidden` | Keeps the link off the course page. |
| `golink quiz https://… --no-push` | Only edits `links.yml`. |
| `golink list` | Shows the current links. |

`golink` is a small wrapper in `~/.local/bin/golink` that runs `golink.py` from this repo with `uv`. It refuses a slug that already exists unless you pass `--update`. It also refuses a bad slug, a non-https address, or a course that isn't in `links.yml`.

## Add or change a link by hand

1. Open `links.yml` and add one line under the course and term:

   ```yaml
         wire:  { title: "Wire It By Hand", to: "https://muhlenberg-cs.github.io/csi330-f26/wire-it-by-hand/" }
   ```

2. Commit and push to `main`. GitHub Actions rebuilds the site, which is usually live within a minute.

You can edit `links.yml` directly on github.com: click the file, then the pencil, then "Commit changes". If you made a mistake, the build fails with a plain-English message under the **Actions** tab, and the old site stays up.

To change where a link goes, edit its `to:`. The short link and its QR code stay the same, so slides never need redoing.

### Rules for a link

| field | |
|---|---|
| slug (left of the `:`) | Lowercase letters, digits and hyphens. Use `/` for a sub-link, as in `wire/board`. It cannot start with a term code. |
| `title` | What students see on the course's link page and the projector view. |
| `to` | The full `https://` address. |
| `hidden: true` | Optional. Keeps the link off the course page; the short link still works. |

A slug must be unique within its term. The build checks this and refuses duplicates.

## Courses and terms

```yaml
courses:
  "330":
    title: CSI 330 Machine Learning
    current: f26
    terms:
      f26:
        wire: { ... }
```

Every link gets two addresses:

| | address | points to |
|---|---|---|
| short | `/go/330/wire` | the `current` term's `wire`; if the current term has none, the newest term that does |
| permanent | `/go/330/f26/wire` | always Fall 2026's `wire`, so old handouts keep working |

Terms are written `f26` (Fall), `s27` (Spring), `u27` (Summer) and `w27` (Winter).

**Next time a course runs:**
1. Add a new term block, e.g. `s27:`.
2. Set `current: s27`.

Short links you re-use in the new term follow it. Short links you don't re-use keep pointing at the old term.

**A new course:** add another block under `courses:`, e.g. `"370":`.

## QR codes

The QR code holds the short link, never the final address, so it keeps working if you change `to:`. The build scans every code back and fails if one doesn't match.

| | address |
|---|---|
| projector view, for a slide or the screen | `hamedyaghoobian.com/go/show/330/wire/` |
| SVG for slides | `hamedyaghoobian.com/go/qr/330/wire.svg` |
| PNG | `hamedyaghoobian.com/go/qr/330/wire.png` |

The course page links to all three for every link.

## Typing mistakes

Students who type `/go/330/WIRE`, `/go/330/Wire/Board` or `/go/330/wire.` are sent to the right link. An unknown link shows a "not found" page that points to the course's link list.

## Preview on your computer (optional)

This needs [uv](https://docs.astral.sh/uv/), which installs the Python packages for you.

```bash
uv run build.py
python3 -m http.server -d _site 8000
```

Then open <http://localhost:8000/go/330/>.

This preview doesn't run the typing-mistake fixes, because `http.server` has no 404 page.

## How it works

`build.py` reads `links.yml` and writes a plain static site to `_site/go/`. GitHub Pages serves this repo at `hamedyaghoobian.com/go/`, because it is a project site under the account whose user site owns that domain.

**Keep in mind.** This only works while `hamedyaghoobian.com` is served by GitHub Pages from the `hamedyaghoobian.github.io` repo. If the domain ever moves to another host (for example Netlify), every `/go/` short link and printed QR code stops working until the same files are served there.

**Design.** The pages wear the faceplate of hamedyaghoobian.com. They load that site's own `/assets/main.css`, fonts and `faceplate.js`. The plate (section keys, theme knob, footer) is a copy in `faceplate/`, with the analytics tag left out. If you change the site's header or footer, copy the change into `faceplate/header.html` or `footer.html`. The page-specific bits (QR tile, projector view) are in `GO_STYLE` and `SHOW_STYLE` in `build.py` and use only the site's colour tokens.

**Redirects.** Each short link is a tiny `index.html` that redirects at once, using both a `<meta refresh>` and JavaScript. It returns HTTP 200, so Canvas and chat previews work. There is no server and no database.

**Privacy.** Nothing is counted or logged. GitHub Pages keeps no visitor statistics that this repo can see.
