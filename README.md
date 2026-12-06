# go: short links for my CS classes

Short, easy-to-type links for slides, handouts, Canvas, the whiteboard and the projector:

```
hamedyaghoobian.com/go/330/wire   →   https://muhlenberg-cs.github.io/csi330-f26/wire-it-by-hand/
```

- Every course's links: `hamedyaghoobian.com/go/330/`. Each link has a QR code and a full-screen projector view.
- All courses: `hamedyaghoobian.com/go/`.

The whole site is generated from one file, [`links.yml`](links.yml).

## Add or change a link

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

**Redirects.** Each short link is a tiny `index.html` that redirects at once, using both a `<meta refresh>` and JavaScript. It returns HTTP 200, so Canvas and chat previews work. There is no server and no database.

**Privacy.** Nothing is counted or logged. GitHub Pages keeps no visitor statistics that this repo can see.
