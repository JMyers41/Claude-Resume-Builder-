"""PDF rendering: turns a resume JSON object into a PDF that follows the
layout of Jacob's current resume (centered name, ruled section headers,
title/date rows, hanging bullets). Layout is fixed here on purpose; the LLM
only ever supplies content."""

from __future__ import annotations

import copy
import io
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.fonts import addMapping
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)
from reportlab.platypus.flowables import HRFlowable

APP_DIR = Path(__file__).resolve().parent
FONTS_DIR = APP_DIR / "fonts"

DEFAULT_ORDER = ["summary", "experience", "education", "skills",
                 "projects", "certifications", "extra"]
DEFAULT_TITLES = {
    "summary": "Professional Summary",
    "experience": "Experience",
    "education": "Education",
    "skills": "Technical Skills",
    "projects": "Projects",
    "certifications": "Certifications",
}
LINK_COLOR = "#1155CC"

# --------------------------------------------------------------------------
# Fonts
# --------------------------------------------------------------------------
_FONT_CACHE: dict | None = None


def _try_family(name: str, files: dict) -> dict | None:
    if not all(Path(p).is_file() for p in files.values()):
        return None
    try:
        for style, path in files.items():
            pdfmetrics.registerFont(TTFont(f"{name}-{style}", str(path)))
        addMapping(name, 0, 0, f"{name}-regular")
        addMapping(name, 1, 0, f"{name}-bold")
        addMapping(name, 0, 1, f"{name}-italic")
        addMapping(name, 1, 1, f"{name}-bolditalic")
    except Exception:
        return None
    return {"family": name, "regular": f"{name}-regular", "bold": f"{name}-bold"}


def get_fonts() -> dict:
    """Pick a serif family. Order: anything dropped into ./fonts
    (e.g. Merriweather static TTFs), Windows Georgia, Linux fallbacks,
    then the built-in Times."""
    global _FONT_CACHE
    if _FONT_CACHE:
        return _FONT_CACHE

    candidates: list[tuple[str, dict]] = []
    if FONTS_DIR.is_dir():
        for reg in sorted(FONTS_DIR.glob("*-Regular.ttf")):
            prefix = reg.name[: -len("-Regular.ttf")]
            candidates.append(("Custom", {
                "regular": reg,
                "bold": FONTS_DIR / f"{prefix}-Bold.ttf",
                "italic": FONTS_DIR / f"{prefix}-Italic.ttf",
                "bolditalic": FONTS_DIR / f"{prefix}-BoldItalic.ttf",
            }))
    win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates.append(("Georgia", {
        "regular": win / "georgia.ttf", "bold": win / "georgiab.ttf",
        "italic": win / "georgiai.ttf", "bolditalic": win / "georgiaz.ttf"}))
    dj = Path("/usr/share/fonts/truetype/dejavu")
    candidates.append(("DejaVuSerif", {
        "regular": dj / "DejaVuSerif.ttf", "bold": dj / "DejaVuSerif-Bold.ttf",
        "italic": dj / "DejaVuSerif-Italic.ttf",
        "bolditalic": dj / "DejaVuSerif-BoldItalic.ttf"}))

    for name, files in candidates:
        got = _try_family(name, files)
        if got:
            _FONT_CACHE = got
            return got
    _FONT_CACHE = {"family": "Times-Roman", "regular": "Times-Roman",
                   "bold": "Times-Bold"}
    return _FONT_CACHE


# --------------------------------------------------------------------------
# Styles
# --------------------------------------------------------------------------
def _styles(base_size: float = 10.0) -> dict:
    f = get_fonts()
    lead = base_size * 1.22
    s = {
        "name": ParagraphStyle("name", fontName=f["bold"], fontSize=base_size + 7,
                               leading=base_size + 10, alignment=TA_CENTER),
        "center": ParagraphStyle("center", fontName=f["regular"], fontSize=base_size,
                                 leading=lead, alignment=TA_CENTER),
        "section": ParagraphStyle("section", fontName=f["bold"], fontSize=base_size + 0.5,
                                  leading=lead + 1),
        "body": ParagraphStyle("body", fontName=f["regular"], fontSize=base_size,
                               leading=lead),
        "row_left": ParagraphStyle("row_left", fontName=f["regular"], fontSize=base_size,
                                   leading=lead),
        "row_right": ParagraphStyle("row_right", fontName=f["regular"], fontSize=base_size,
                                    leading=lead, alignment=TA_RIGHT),
        "subhead": ParagraphStyle("subhead", fontName=f["bold"], fontSize=base_size,
                                  leading=lead),
        "bullet": ParagraphStyle("bullet", fontName=f["regular"], fontSize=base_size,
                                 leading=lead, leftIndent=26, bulletIndent=12,
                                 bulletFontName=f["regular"], bulletFontSize=base_size),
    }
    return s


def _e(text) -> str:
    return escape(str(text or "")).strip()


def _link(text: str, url: str | None) -> str:
    if not url:
        return _e(text)
    return f'<a href="{escape(url, {chr(34): "&quot;"})}" color="{LINK_COLOR}"><u>{_e(text)}</u></a>'


def _row(left_markup: str, right_text: str, st: dict, width: float) -> Table:
    rs = st["row_right"]
    right_w = min(width * 0.35,
                  pdfmetrics.stringWidth(str(right_text or ""), rs.fontName, rs.fontSize) + 8)
    t = Table([[Paragraph(left_markup, st["row_left"]),
                Paragraph(_e(right_text), rs)]],
              colWidths=[width - right_w, right_w])
    t.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def _bullet(markup: str, st: dict) -> Paragraph:
    return Paragraph(markup, st["bullet"], bulletText="\u2022")


def _item_markup(item: dict) -> str:
    """Bullet item with optional bold lead-in label ("Techniques used: ...")."""
    label = (item.get("label") or item.get("name") or "").strip()
    text = _e(item.get("text"))
    if label:
        sep = "" if label.endswith(":") else ":"
        return f"<b>{_e(label)}{sep}</b> {text}"
    return text


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
def _section_header(title: str, st: dict) -> list:
    return [Paragraph(_e(title), st["section"]),
            HRFlowable(width="100%", thickness=0.8, color=colors.black,
                       spaceBefore=0.5, spaceAfter=2.5)]


def _build_story(r: dict, st: dict, width: float) -> list:
    story: list = []
    titles = {**DEFAULT_TITLES, **(r.get("section_titles") or {})}

    # Header
    story.append(Paragraph(_e(r.get("name")), st["name"]))
    story.append(HRFlowable(width="100%", thickness=1.8, color=colors.black,
                            spaceBefore=1, spaceAfter=2))
    if r.get("location"):
        story.append(Paragraph(_e(r["location"]), st["center"]))
    contacts = [c for c in (r.get("contacts") or []) if c.get("text")]
    if contacts:
        story.append(Paragraph("  |  ".join(_link(c["text"], c.get("url"))
                                            for c in contacts), st["center"]))
    story.append(Spacer(1, 10))

    gap = Spacer(1, 9)
    order = r.get("section_order") or DEFAULT_ORDER

    for key in order:
        if key == "summary" and (r.get("summary") or "").strip():
            story += _section_header(titles["summary"], st)
            story.append(Paragraph(_e(r["summary"]), st["body"]))
            story.append(gap)

        elif key == "experience" and r.get("experience"):
            head = _section_header(titles["experience"], st)
            for i, job in enumerate(r["experience"]):
                left = f"<b>{_e(job.get('title'))} - {_e(job.get('company'))}</b>"
                if job.get("location"):
                    left += f", {_e(job['location'])}"
                dates = " \u2013 ".join(x for x in [job.get("start"), job.get("end")] if x)
                block = [_row(left, dates, st, width)]
                bullets = [_bullet(_e(b.get("text")), st) for b in job.get("bullets") or []
                           if (b.get("text") or "").strip()]
                # keep the title row with its first two bullets
                first = KeepTogether((head if i == 0 else []) + block + bullets[:2])
                story.append(first)
                story += bullets[2:]
                story.append(Spacer(1, 7))
            story[-1] = gap

        elif key == "education" and r.get("education"):
            rows = []
            for ed in r["education"]:
                left = f"<b>{_e(ed.get('degree'))},</b> {_e(ed.get('institution'))}"
                rows.append(_row(left, ed.get("dates", ""), st, width))
                for d in ed.get("details") or []:
                    txt = d.get("text") if isinstance(d, dict) else d
                    if txt:
                        rows.append(_bullet(_e(txt), st))
            story.append(KeepTogether(_section_header(titles["education"], st) + rows))
            story.append(gap)

        elif key == "skills" and r.get("skills"):
            head = _section_header(titles["skills"], st)
            for i, cat in enumerate(r["skills"]):
                items = [it for it in cat.get("items") or [] if (it.get("text") or "").strip()]
                if not items:
                    continue
                block = [Paragraph(_e(cat.get("category")), st["subhead"])] + \
                        [_bullet(_item_markup(it), st) for it in items]
                story.append(KeepTogether((head if i == 0 else []) + block))
                head = [] if i == 0 else head
            story.append(gap)

        elif key == "projects" and (r.get("projects") or {}).get("items"):
            p = r["projects"]
            block = _section_header(titles["projects"], st)
            link = p.get("link") or {}
            if link.get("url"):
                lbl = link.get("label") or "Link"
                block.append(Paragraph(f"<b>{_e(lbl)}:</b> {_link(link['url'], link['url'])}",
                                       st["body"]))
            items = [_bullet(_item_markup(it), st) for it in p["items"]
                     if (it.get("text") or "").strip()]
            story.append(KeepTogether(block + items[:2]))
            story += items[2:]
            story.append(gap)

        elif key == "certifications" and r.get("certifications"):
            rows = []
            for c in r["certifications"]:
                parts = f"<b>{_e(c.get('issuer'))}</b> {_e(c.get('name'))}".strip()
                if c.get("date"):
                    parts += f", {_e(c['date'])}"
                rows.append(Paragraph(parts, st["body"]))
            story.append(KeepTogether(_section_header(titles["certifications"], st) + rows))
            story.append(gap)

        elif key == "extra":
            for sec in r.get("extra_sections") or []:
                items = [_bullet(_item_markup(it), st) for it in sec.get("items") or []
                         if (it.get("text") or "").strip()]
                if items:
                    story.append(KeepTogether(_section_header(sec.get("title", ""), st) + items[:2]))
                    story += items[2:]
                    story.append(gap)

    while story and isinstance(story[-1], Spacer):
        story.pop()
    return story


def render(resume: dict, base_size: float = 10.0) -> tuple[bytes, int]:
    """Render to PDF bytes. Returns (pdf_bytes, page_count)."""
    buf = io.BytesIO()
    margin_x, margin_y = 1.0 * inch, 0.8 * inch
    doc = SimpleDocTemplate(
        buf, pagesize=LETTER, leftMargin=margin_x, rightMargin=margin_x,
        topMargin=margin_y, bottomMargin=margin_y,
        title=f"{resume.get('name', '')} - Resume", author=resume.get("name", ""),
        subject=resume.get("target_role", "") or "Resume", creator="Resume Builder")
    width = LETTER[0] - 2 * margin_x - 12  # frame has 6pt padding per side
    doc.build(_build_story(resume, _styles(base_size), width))
    return buf.getvalue(), doc.page


# --------------------------------------------------------------------------
# Fit to page limit by dropping the lowest-priority items
# --------------------------------------------------------------------------
def _trim_candidates(r: dict) -> list[tuple]:
    """Items that may be dropped: (priority, position, path, text).
    Priority 1 = must keep ... 5 = first to cut. Later position breaks ties,
    so older/lower content goes first. Each job keeps at least one bullet."""
    out = []
    pos = 0
    for ji, job in enumerate(r.get("experience") or []):
        bl = job.get("bullets") or []
        if len(bl) <= 1:
            pos += len(bl)
            continue
        for bi, b in enumerate(bl):
            out.append((b.get("priority", 3), pos, ("experience", ji, bi), b.get("text", "")))
            pos += 1
    for ci, cat in enumerate(r.get("skills") or []):
        for ii, it in enumerate(cat.get("items") or []):
            out.append((it.get("priority", 3), pos, ("skills", ci, ii), it.get("text", "")))
            pos += 1
    for ii, it in enumerate((r.get("projects") or {}).get("items") or []):
        out.append((it.get("priority", 3), pos, ("projects", ii), it.get("text", "")))
        pos += 1
    for si, sec in enumerate(r.get("extra_sections") or []):
        for ii, it in enumerate(sec.get("items") or []):
            out.append((it.get("priority", 3), pos, ("extra", si, ii), it.get("text", "")))
            pos += 1
    return out


def _drop(r: dict, path: tuple) -> None:
    kind = path[0]
    if kind == "experience":
        r["experience"][path[1]]["bullets"].pop(path[2])
    elif kind == "skills":
        r["skills"][path[1]]["items"].pop(path[2])
    elif kind == "projects":
        r["projects"]["items"].pop(path[1])
    elif kind == "extra":
        r["extra_sections"][path[1]]["items"].pop(path[2])


def fit(resume: dict, max_pages: int = 2, base_size: float = 10.0,
        min_size: float = 9.5) -> dict:
    """Render at base_size; if over the page limit, step the font down by
    0.5pt (not below min_size); if still over, drop priority>=4 items
    (lowest first). Priority 1-3 content is never cut automatically; if it
    still does not fit, the result says so and the user decides."""
    r = copy.deepcopy(resume)
    dropped: list[str] = []
    pdf, pages = render(r, base_size)
    while pages > max_pages and base_size - 0.5 >= min_size:
        base_size -= 0.5
        pdf, pages = render(r, base_size)
    while pages > max_pages:
        cands = [c for c in _trim_candidates(r) if c[0] >= 4]
        if not cands:
            break
        cands.sort(key=lambda c: (-c[0], -c[1]))
        _, _, path, text = cands[0]
        _drop(r, path)
        dropped.append(text)
        pdf, pages = render(r, base_size)
    return {"pdf": pdf, "pages": pages, "dropped": dropped, "resume": r,
            "fits": pages <= max_pages, "font_size": base_size}
