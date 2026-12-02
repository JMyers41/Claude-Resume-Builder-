"""Claude API layer: profile extraction, listing analysis, tailoring, revision.

The model never writes job titles, companies, dates, degrees or
certifications. Those are copied from the master profile by code in
assemble(). Every generated line must cite the profile ids it is based on;
lines whose citations are missing or invalid are flagged in the UI."""

from __future__ import annotations

import base64
import copy
import json

# --------------------------------------------------------------------------
# Profile ids
# --------------------------------------------------------------------------

def index_profile(p: dict) -> dict[str, str]:
    """Map stable ids -> source text. Ids: S summary, E1 job, E1.2 bullet,
    D1 education, K1.2 skill item, P1 project, C1 cert, X1.2 extra item,
    F1 confirmed fact."""
    idx: dict[str, str] = {}
    if p.get("summary"):
        idx["S"] = p["summary"]
    for i, job in enumerate(p.get("experience") or [], 1):
        idx[f"E{i}"] = f"{job.get('title')} - {job.get('company')} ({job.get('start')} – {job.get('end')})"
        for j, b in enumerate(job.get("bullets") or [], 1):
            idx[f"E{i}.{j}"] = b.get("text", "")
    for i, ed in enumerate(p.get("education") or [], 1):
        idx[f"D{i}"] = f"{ed.get('degree')}, {ed.get('institution')} ({ed.get('dates')})"
    for i, cat in enumerate(p.get("skills") or [], 1):
        for j, it in enumerate(cat.get("items") or [], 1):
            lbl = f"{it['label']}: " if it.get("label") else ""
            idx[f"K{i}.{j}"] = f"({cat.get('category')}) {lbl}{it.get('text', '')}"
    for i, it in enumerate((p.get("projects") or {}).get("items") or [], 1):
        idx[f"P{i}"] = f"{it.get('name')}: {it.get('text', '')}"
    for i, c in enumerate(p.get("certifications") or [], 1):
        idx[f"C{i}"] = f"{c.get('issuer')} {c.get('name')}, {c.get('date')}"
    for i, sec in enumerate(p.get("extra_sections") or [], 1):
        for j, it in enumerate(sec.get("items") or [], 1):
            idx[f"X{i}.{j}"] = f"({sec.get('title')}) {it.get('text', '')}"
    for i, f in enumerate(p.get("facts") or [], 1):
        idx[f"F{i}"] = f.get("text", "")
    return idx


def profile_for_prompt(p: dict) -> str:
    idx = index_profile(p)
    lines = [f"Name: {p.get('name')}", f"Location: {p.get('location')}", ""]
    for k, v in idx.items():
        indent = "  " if "." in k else ""
        lines.append(f"{indent}[{k}] {v}")
    if p.get("projects", {}).get("link", {}).get("url"):
        lines.append(f"(Projects link: {p['projects']['link']['url']})")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# JSON schemas for forced tool output
# --------------------------------------------------------------------------
_BASIS = {"type": "array", "items": {"type": "string"},
          "description": "Profile ids this line is based on, e.g. [\"E1.3\", \"F2\"]."}
_PRIORITY = {"type": "integer",
             "description": "1-5. 1 essential for this listing ... 4 filler, 5 cut first."}
_LINE = {"type": "object", "properties": {"text": {"type": "string"}, "basis": _BASIS,
                                          "priority": _PRIORITY},
         "required": ["text", "basis", "priority"]}

TAILOR_TOOL = {
    "name": "submit_resume",
    "description": "Submit the tailored resume content.",
    "input_schema": {
        "type": "object",
        "properties": {
            "section_order": {"type": "array", "items": {"type": "string", "enum": [
                "summary", "experience", "education", "skills", "projects",
                "certifications", "extra"]}},
            "summary": {"type": "object", "properties": {
                "text": {"type": "string"}, "basis": _BASIS}, "required": ["text", "basis"]},
            "experience": {"type": "array", "items": {"type": "object", "properties": {
                "job_id": {"type": "string", "description": "E1, E2 ... from the profile"},
                "bullets": {"type": "array", "items": _LINE}},
                "required": ["job_id", "bullets"]}},
            "education_ids": {"type": "array", "items": {"type": "string"}},
            "certification_ids": {"type": "array", "items": {"type": "string"}},
            "skills": {"type": "array", "items": {"type": "object", "properties": {
                "category": {"type": "string"},
                "items": {"type": "array", "items": {"type": "object", "properties": {
                    "label": {"type": "string", "description": "Optional bold lead-in; empty string if none."},
                    "text": {"type": "string"}, "basis": _BASIS, "priority": _PRIORITY},
                    "required": ["label", "text", "basis", "priority"]}}},
                "required": ["category", "items"]}},
            "projects": {"type": "object", "properties": {
                "include_link": {"type": "boolean"},
                "items": {"type": "array", "items": {"type": "object", "properties": {
                    "name": {"type": "string"}, "text": {"type": "string"},
                    "basis": _BASIS, "priority": _PRIORITY},
                    "required": ["name", "text", "basis", "priority"]}}},
                "required": ["include_link", "items"]},
            "extra_sections": {"type": "array", "items": {"type": "object", "properties": {
                "title": {"type": "string"}, "items": {"type": "array", "items": _LINE}},
                "required": ["title", "items"]}},
            "change_log": {"type": "array", "items": {"type": "string"},
                           "description": "Meaningful choices made, for the user to review."},
            "warnings": {"type": "array", "items": {"type": "string"},
                         "description": "Things the user should double-check."},
        },
        "required": ["section_order", "summary", "experience", "education_ids",
                     "certification_ids", "skills", "projects", "extra_sections",
                     "change_log", "warnings"],
    },
}

ANALYZE_TOOL = {
    "name": "submit_analysis",
    "description": "Submit the job listing analysis.",
    "input_schema": {
        "type": "object",
        "properties": {
            "company": {"type": "string"},
            "role": {"type": "string"},
            "fit_summary": {"type": "string"},
            "requirements": {"type": "array", "items": {"type": "object", "properties": {
                "requirement": {"type": "string"},
                "importance": {"type": "string", "enum": ["must", "nice"]},
                "evidence": {"type": "string", "enum": ["strong", "partial", "none"]},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "note": {"type": "string"}},
                "required": ["requirement", "importance", "evidence", "evidence_ids", "note"]}},
            "questions": {"type": "array", "items": {"type": "object", "properties": {
                "id": {"type": "string"},
                "type": {"type": "string", "enum": ["qualification", "metric", "formatting", "preference"]},
                "question": {"type": "string"},
                "why": {"type": "string"}},
                "required": ["id", "type", "question", "why"]}},
            "listing_page_limit": {"type": "integer",
                                   "description": "Page limit the listing states, or 0 if none."},
        },
        "required": ["company", "role", "fit_summary", "requirements", "questions",
                     "listing_page_limit"],
    },
}

_P_ITEM = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
EXTRACT_TOOL = {
    "name": "submit_profile",
    "description": "Submit the transcribed resume.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string"}, "location": {"type": "string"},
            "contacts": {"type": "array", "items": {"type": "object", "properties": {
                "text": {"type": "string"}, "url": {"type": "string"}}, "required": ["text", "url"]}},
            "section_order": {"type": "array", "items": {"type": "string", "enum": [
                "summary", "experience", "education", "skills", "projects",
                "certifications", "extra"]}},
            "section_titles": {"type": "object", "properties": {
                k: {"type": "string"} for k in ["summary", "experience", "education",
                                                "skills", "projects", "certifications"]}},
            "summary": {"type": "string"},
            "experience": {"type": "array", "items": {"type": "object", "properties": {
                "title": {"type": "string"}, "company": {"type": "string"},
                "location": {"type": "string"}, "start": {"type": "string"},
                "end": {"type": "string"}, "bullets": {"type": "array", "items": _P_ITEM}},
                "required": ["title", "company", "location", "start", "end", "bullets"]}},
            "education": {"type": "array", "items": {"type": "object", "properties": {
                "degree": {"type": "string"}, "institution": {"type": "string"},
                "dates": {"type": "string"}, "details": {"type": "array", "items": {"type": "string"}}},
                "required": ["degree", "institution", "dates", "details"]}},
            "skills": {"type": "array", "items": {"type": "object", "properties": {
                "category": {"type": "string"},
                "items": {"type": "array", "items": {"type": "object", "properties": {
                    "label": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["label", "text"]}}}, "required": ["category", "items"]}},
            "projects": {"type": "object", "properties": {
                "link": {"type": "object", "properties": {"label": {"type": "string"},
                                                          "url": {"type": "string"}}},
                "items": {"type": "array", "items": {"type": "object", "properties": {
                    "name": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["name", "text"]}}}, "required": ["items"]},
            "certifications": {"type": "array", "items": {"type": "object", "properties": {
                "issuer": {"type": "string"}, "name": {"type": "string"}, "date": {"type": "string"}},
                "required": ["issuer", "name", "date"]}},
            "extra_sections": {"type": "array", "items": {"type": "object", "properties": {
                "title": {"type": "string"}, "items": {"type": "array", "items": _P_ITEM}},
                "required": ["title", "items"]}},
        },
        "required": ["name", "location", "contacts", "section_order", "section_titles",
                     "summary", "experience", "education", "skills", "projects",
                     "certifications", "extra_sections"],
    },
}

# --------------------------------------------------------------------------
# Prompts
# --------------------------------------------------------------------------
EXTRACT_SYSTEM = """You transcribe a resume into structured data.
Copy text verbatim: do not rephrase, correct, shorten or summarize anything.
Join bullets that wrap across lines into one string. Keep original
punctuation and dashes. A skill line with a bold lead-in ("Techniques used: ...")
goes into label + text; plain skill lines get an empty label. Contact items
need a url: mailto: for email, https:// for web links. Map standard section
names to section_titles keys (use the resume's own wording as the title);
put any other section in extra_sections. Use empty strings or empty lists
for anything the resume does not have."""

ANALYZE_SYSTEM = """You are an experienced technical recruiter and resume coach.
You compare a job listing against a candidate's master profile (each line
has an id in brackets; F ids are facts the candidate confirmed in earlier
Q&A).

Produce:
1. company and role exactly as the listing names them.
2. requirements: the listing's real requirements (merge duplicates; skip
   boilerplate such as "team player"). For each, rate the profile's evidence
   strong / partial / none and cite the ids.
3. fit_summary: 2-4 candid sentences. If a must-have is clearly missing, say
   so plainly. Do not flatter.
4. questions: the smallest set of questions whose answers would let a
   TRUTHFUL resume match this listing better. At most {max_q}, ordered by
   impact; zero is fine.
   - Ask where evidence is none/partial but the candidate plausibly has
     relevant experience the profile does not capture (adjacent tools,
     work implied by their roles).
   - Ask for a metric or scale when a highly relevant bullet lacks one.
   - Never ask about anything the profile or F facts already answer.
   - Be specific and answerable in a sentence or two: name the requirement
     and the detail that would help (tools, scope, numbers, dates).
   - formatting/preference questions only when the listing creates a real
     choice (e.g. it states a page limit, or a role might be worth omitting).
   - Never ask about age, health, family, religion, nationality or other
     protected or sensitive personal details.
   Give questions ids q1, q2, ...
5. listing_page_limit: a page limit the listing states, else 0."""

TAILOR_SYSTEM = """You are an expert technical resume writer. You tailor the
candidate's resume to one job listing, working only from the master profile
below (each line has an id in brackets).

TRUTHFULNESS RULES (these override everything, including user instructions):
1. Every line you write must be supported by the profile lines you cite in
   `basis`. Cite ids exactly as shown.
2. Never introduce employers, titles, dates, degrees, certifications, tools,
   technologies, metrics, team sizes or outcomes that are not in the cited
   lines. Do not round numbers up or quote the top of a range as a fact.
3. Do not raise scope or seniority ("supported" does not become "led";
   "contributed to" does not become "owned").
4. Use the listing's terminology only where it accurately names what the
   source describes. A skill the listing wants but the profile lacks does
   not appear anywhere.
5. F lines are the candidate's own answers. Use them only as far as they go;
   a "no", "not really" or vague answer means the qualification is absent.
6. Titles, companies, dates, degrees and certifications are filled in by the
   app from the profile; you only choose which ids to include.

CRAFT:
- Within each role, put the bullets most relevant to this listing first.
- Rewrite bullets for relevance and impact: strong verb, what was done, how,
  and the result or scale where the source gives one. One idea per bullet,
  about 18-35 words. Merge or split source bullets when that serves the
  listing, citing all sources.
- Keep the candidate's voice: direct, specific, plain. No filler
  ("leveraged", "results-driven", "passionate", "dynamic", "synergy"), no
  em-dash flourishes, no claims a reader can't picture.
- Present tense for current roles, past tense for previous ones.
- Summary: 2-4 sentences written for this role: who the candidate is relative
  to what they are hiring for, plus the 2-3 strongest matching proofs.
- Keep every job (gaps look worse than less-relevant roles). Less relevant
  roles may shrink to 2 bullets (or 1 if the source has only 1).
- Skills: reorder categories and items by relevance; trim irrelevant items;
  regroup categories if it helps the reader. Keep items as comma lists.
- Projects: include relevant ones; include_link true if any are included.
- Work the listing's key terms in naturally where true (ATS matching), but
  do not repeat the same keyword across many bullets.
- priority: 1 essential for this listing, 2 strong, 3 useful, 4 filler that
  may be cut for space, 5 cut first. The app automatically removes 4s and 5s
  if the page limit is exceeded, never 1-3.
- Page target: {max_pages} page(s), US Letter, ~10pt serif, 1in side margins.
  A full page holds roughly 50 lines of body text, and a bullet usually takes
  2 lines. Write to fit; prefer cutting weak material yourself.
- change_log: the meaningful decisions (what you emphasized, cut, merged,
  reworded and why), one short line each.
- warnings: listing requirements you could not support, any citation that is
  a stretch, and anything that conflicted with the user's instructions.

MASTER PROFILE:
{profile}"""

REVISE_NOTE = """You are revising a resume you tailored earlier. The current
version is below as JSON in the same structure you submit. Apply the user's
feedback, change nothing else unless needed to stay within the page target,
and submit the complete resume again. The truthfulness rules still apply; if
the feedback asks for something they forbid, do not do it and add a warning
explaining why."""


# --------------------------------------------------------------------------
# API calls
# --------------------------------------------------------------------------
class LLMError(RuntimeError):
    pass


def _client(settings: dict):
    try:
        import anthropic
    except ImportError as e:
        raise LLMError("The 'anthropic' package is not installed. Run start.bat again.") from e
    key = (settings.get("api_key") or "").strip()
    import os
    key = key or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise LLMError("No API key. Add one in Settings (or set ANTHROPIC_API_KEY).")
    return anthropic.Anthropic(api_key=key, max_retries=3)


def strictify(schema):
    """Make a JSON schema acceptable for strict tool use: every object gets
    additionalProperties: false and lists all its properties as required;
    numeric range keywords (not in the strict subset) are dropped."""
    if isinstance(schema, list):
        return [strictify(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strictify(v) for k, v in schema.items()
           if k not in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")}
    if out.get("type") == "object":
        out["additionalProperties"] = False
        if "properties" in out:
            out["required"] = list(out["properties"].keys())
    return out


def _request(client, settings, system, messages, tool, max_tokens, effort, strict=True):
    schema = strictify(tool["input_schema"]) if strict else tool["input_schema"]
    kwargs = dict(
        model=settings.get("model") or "claude-opus-5-5",
        max_tokens=max_tokens,
        system=system,
        tools=[{**tool, "input_schema": schema, **({"strict": True} if strict else {})}],
        tool_choice={"type": "auto"},  # forced tool use isn't supported on newer models
        messages=messages,
    )
    if effort:
        kwargs["extra_body"] = {"output_config": {"effort": effort}}
    with client.messages.stream(**kwargs) as stream:
        return stream.get_final_message()


def _call(settings: dict, system: str, content: list, tool: dict, max_tokens: int = 32000,
          effort: str | None = None) -> dict:
    """One structured call. The model is told to answer by calling `tool`;
    if it replies in prose instead, retry once with a firmer instruction.
    max_tokens covers thinking too (thinking is always on for Opus 5.5)."""
    client = _client(settings)
    effort = effort if effort is not None else (settings.get("effort") or None)
    system = (system + f"\n\nRespond only by calling the {tool['name']} tool with the complete "
              "result. Do not reply in plain text.")
    messages = [{"role": "user", "content": content}]
    strict = True
    for attempt in range(2):
        msg = None
        for _fix in range(3):  # drop an unsupported option and retry, at most twice
            try:
                msg = _request(client, settings, system, messages, tool, max_tokens, effort, strict)
                break
            except Exception as e:
                err = str(e).lower()
                if "400" in err and effort and "effort" in err:
                    effort = None          # model doesn't take an effort setting
                elif "400" in err and strict and ("strict" in err or "schema" in err):
                    strict = False         # schema outside the strict subset
                else:  # surface API errors (auth, model name, network) to the UI
                    raise LLMError(f"Claude API error: {e}") from e
        if msg is None:
            raise LLMError("Claude API rejected the request settings. Try another model.")
        if msg.stop_reason == "max_tokens":
            raise LLMError("The response was cut off (max tokens). Try again, or lower the "
                           "effort setting.")
        for block in msg.content:
            if block.type == "tool_use" and block.name == tool["name"]:
                return block.input
        messages = [{"role": "user", "content": content + [
            {"type": "text", "text": f"Call the {tool['name']} tool now with the full result."}]}]
    raise LLMError("Claude replied without the structured result twice. Try again.")


def doc_blocks(source: dict | None, label: str) -> list:
    """source: {"kind": "text"|"pdf"|"image", "text"?, "data_b64"?, "media_type"?}"""
    if not source:
        return []
    if source["kind"] == "pdf":
        return [{"type": "text", "text": f"{label} (attached PDF):"},
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": source["data_b64"]}}]
    if source["kind"] == "image":
        return [{"type": "text", "text": f"{label} (attached image):"},
                {"type": "image", "source": {"type": "base64", "media_type": source["media_type"],
                                             "data": source["data_b64"]}}]
    return [{"type": "text", "text": f"<{label.lower().replace(' ', '_')}>\n{source['text']}\n"
                                     f"</{label.lower().replace(' ', '_')}>"}]


def extract_profile(settings: dict, source: dict) -> dict:
    content = doc_blocks(source, "Resume") + [
        {"type": "text", "text": "Transcribe this resume with submit_profile."}]
    p = _call(settings, EXTRACT_SYSTEM, content, EXTRACT_TOOL, effort="medium")
    p.setdefault("facts", [])
    p.setdefault("extra_sections", [])
    return p


def analyze(settings: dict, profile: dict, listing: dict, notes: str = "") -> dict:
    system = ANALYZE_SYSTEM.format(max_q=int(settings.get("max_questions", 8)))
    content = [{"type": "text", "text": "<master_profile>\n" + profile_for_prompt(profile) +
                "\n</master_profile>"}]
    content += doc_blocks(listing, "Job listing")
    if notes.strip():
        content.append({"type": "text", "text": f"Candidate's notes about this application: {notes}"})
    content.append({"type": "text", "text": "Analyze with submit_analysis."})
    return _call(settings, system, content, ANALYZE_TOOL, max_tokens=24000)


def _answers_text(analysis: dict, answers: dict) -> str:
    lines = []
    for q in analysis.get("questions") or []:
        a = (answers.get(q["id"]) or "").strip()
        if a:
            lines.append(f"Q ({q['type']}): {q['question']}\nA: {a}")
    return "\n\n".join(lines)


def tailor(settings: dict, profile: dict, listing: dict, analysis: dict, answers: dict,
           instructions: str, max_pages: int) -> dict:
    system = TAILOR_SYSTEM.format(max_pages=max_pages, profile=profile_for_prompt(profile))
    content = doc_blocks(listing, "Job listing")
    content.append({"type": "text", "text": "<analysis>\n" + json.dumps(
        {k: analysis.get(k) for k in ("company", "role", "fit_summary", "requirements")},
        indent=1) + "\n</analysis>"})
    qa = _answers_text(analysis, answers)
    if qa:
        content.append({"type": "text", "text": "<clarifying_answers>\n" + qa +
                        "\n</clarifying_answers>\n(Qualification and metric answers also appear "
                        "in the profile as F lines; cite those ids. Formatting/preference answers "
                        "guide layout and content choices.)"})
    if instructions.strip():
        content.append({"type": "text", "text": f"<user_instructions>\n{instructions}\n</user_instructions>"})
    content.append({"type": "text", "text": "Write the tailored resume with submit_resume."})
    return _call(settings, system, content, TAILOR_TOOL)


def revise(settings: dict, profile: dict, listing: dict, compact: dict, feedback: str,
           max_pages: int) -> dict:
    system = TAILOR_SYSTEM.format(max_pages=max_pages, profile=profile_for_prompt(profile))
    current = {k: v for k, v in compact.items() if k not in ("change_log", "warnings")}
    content = doc_blocks(listing, "Job listing") + [
        {"type": "text", "text": REVISE_NOTE},
        {"type": "text", "text": "<current_resume>\n" + json.dumps(current, indent=1) +
         "\n</current_resume>"},
        {"type": "text", "text": f"<feedback>\n{feedback}\n</feedback>"},
    ]
    return _call(settings, system, content, TAILOR_TOOL)


# --------------------------------------------------------------------------
# Assemble model output + profile -> renderable resume, and audit citations
# --------------------------------------------------------------------------
def assemble(profile: dict, compact: dict) -> tuple[dict, list[dict]]:
    """Returns (resume for render.py, flags). Flags list lines with no valid
    citation, and any job/education/cert id that does not exist."""
    idx = index_profile(profile)
    flags: list[dict] = []

    def audit(where: str, line: dict) -> dict:
        basis = [b for b in (line.get("basis") or [])]
        if basis == ["USER"]:  # line the user wrote themselves in the editor
            out = dict(line)
            out["sources"] = [{"id": "USER", "text": "Written by you in the editor"}]
            return out
        bad = [b for b in basis if b not in idx]
        good = [b for b in basis if b in idx]
        out = dict(line)
        try:
            out["priority"] = min(5, max(1, int(line.get("priority", 3))))
        except (TypeError, ValueError):
            out["priority"] = 3
        out["sources"] = [{"id": b, "text": idx[b]} for b in good]
        if not good or bad:
            flags.append({"where": where, "text": line.get("text", ""),
                          "problem": f"unknown source id(s): {', '.join(bad)}" if bad
                          else "no source cited"})
            out["flagged"] = True
        return out

    r = {k: copy.deepcopy(profile.get(k)) for k in ("name", "location", "contacts", "section_titles")}
    r["section_order"] = compact.get("section_order") or profile.get("section_order")
    s = compact.get("summary") or {}
    r["summary"] = s.get("text", "")
    r["summary_meta"] = audit("Summary", s) if s.get("text") else None

    jobs = profile.get("experience") or []
    r["experience"] = []
    for cj in compact.get("experience") or []:
        jid = cj.get("job_id", "")
        try:
            src = jobs[int(jid.lstrip("E")) - 1]
        except (ValueError, IndexError):
            flags.append({"where": "Experience", "text": jid, "problem": "unknown job id; role skipped"})
            continue
        r["experience"].append({
            "job_id": jid, "title": src.get("title"), "company": src.get("company"),
            "location": src.get("location", ""), "start": src.get("start"), "end": src.get("end"),
            "bullets": [audit(f"{src.get('title')} - {src.get('company')}", b)
                        for b in cj.get("bullets") or []]})

    def pick(items: list, ids: list, prefix: str, label: str) -> list:
        out = []
        for i in ids or []:
            try:
                out.append(copy.deepcopy(items[int(str(i).lstrip(prefix)) - 1]))
            except (ValueError, IndexError):
                flags.append({"where": label, "text": i, "problem": "unknown id; skipped"})
        return out

    r["education"] = pick(profile.get("education") or [], compact.get("education_ids"), "D", "Education")
    r["certifications"] = pick(profile.get("certifications") or [],
                               compact.get("certification_ids"), "C", "Certifications")
    r["skills"] = [{"category": c.get("category"),
                    "items": [audit(f"Skills / {c.get('category')}", it) for it in c.get("items") or []]}
                   for c in compact.get("skills") or []]
    cp = compact.get("projects") or {}
    plink = (profile.get("projects") or {}).get("link")
    r["projects"] = {"link": plink if cp.get("include_link") else None,
                     "items": [audit(f"Projects / {it.get('name')}", it) for it in cp.get("items") or []]}
    r["extra_sections"] = [{"title": sec.get("title"),
                            "items": [audit(sec.get("title", "Extra"), it) for it in sec.get("items") or []]}
                           for sec in compact.get("extra_sections") or []]
    return r, flags
