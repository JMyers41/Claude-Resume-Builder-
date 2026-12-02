"""Resume Builder: local web app. Run `python app.py` (or start.bat) and it
opens in your browser at http://127.0.0.1:8765."""

from __future__ import annotations

import base64
import copy
import io
import json
import os
import re
import subprocess
import sys
import threading
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import llm
import render
import storage

APP_DIR = Path(__file__).resolve().parent
STATIC = APP_DIR / "static"
PORT = int(os.environ.get("RESUME_BUILDER_PORT", "8765"))
CSRF_HEADER = "X-Resume-Builder"


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


# --------------------------------------------------------------------------
# Uploads -> LLM source blocks
# --------------------------------------------------------------------------
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp", ".gif": "image/gif"}


def to_source(payload: dict | None, text: str = "") -> dict | None:
    if payload and payload.get("data_b64"):
        name = payload.get("filename", "")
        ext = Path(name).suffix.lower()
        raw = base64.b64decode(payload["data_b64"])
        if ext == ".pdf":
            return {"kind": "pdf", "data_b64": payload["data_b64"], "filename": name}
        if ext in IMAGE_TYPES:
            return {"kind": "image", "media_type": IMAGE_TYPES[ext],
                    "data_b64": payload["data_b64"], "filename": name}
        if ext == ".docx":
            try:
                import docx
            except ImportError:
                raise ApiError("python-docx is not installed; run start.bat again.")
            d = docx.Document(io.BytesIO(raw))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for row in t.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
            return {"kind": "text", "text": "\n".join(parts), "filename": name}
        if ext in (".txt", ".md", ".html", ".htm", ".rtf", ""):
            s = raw.decode("utf-8", errors="replace")
            if ext in (".html", ".htm"):
                s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
                s = re.sub(r"<[^>]+>", " ", s)
                s = re.sub(r"[ \t]+", " ", s)
            return {"kind": "text", "text": s, "filename": name}
        raise ApiError(f"Unsupported file type: {ext}. Use PDF, DOCX, TXT, or an image.")
    if text.strip():
        return {"kind": "text", "text": text.strip()}
    return None


# --------------------------------------------------------------------------
# Job helpers
# --------------------------------------------------------------------------
def _job_profile(job: dict) -> dict:
    return job["profile_snapshot"]


def _render_job(job: dict, settings: dict) -> dict:
    resume, flags = llm.assemble(_job_profile(job), job["compact"])
    res = render.fit(resume, int(job.get("max_pages") or settings["max_pages"]),
                     float(settings["font_size"]), float(settings["min_font_size"]))
    storage.write_preview(job["id"], res["pdf"])
    job["resume"] = resume
    job["flags"] = flags
    job["render"] = {"pages": res["pages"], "fits": res["fits"], "dropped": res["dropped"],
                     "font_size": res["font_size"]}
    job["version"] = int(job.get("version", 0)) + 1
    job["stage"] = "review"
    return job


def _push_compact(job: dict, compact: dict) -> None:
    if job.get("compact"):
        job.setdefault("history", []).append(job["compact"])
        job["history"] = job["history"][-15:]
    job["compact"] = compact


def _job_view(job: dict) -> dict:
    """What the UI needs (drops big blobs)."""
    v = {k: job.get(k) for k in ("id", "created", "stage", "analysis", "answers", "notes",
                                 "instructions", "max_pages", "compact", "resume", "flags",
                                 "render", "version", "saved_path", "filename", "facts_added")}
    lst = job.get("listing") or {}
    v["listing_preview"] = (lst.get("text") or "")[:6000] if lst.get("kind") == "text" \
        else f"[{lst.get('kind', '').upper()} file: {lst.get('filename', '')}]"
    v["can_undo"] = bool(job.get("history"))
    return v


# --------------------------------------------------------------------------
# API handlers
# --------------------------------------------------------------------------
def api_state(_):
    return {"settings": storage.public_settings(), "profile": storage.load_profile(),
            "jobs": storage.list_jobs()}


def api_settings(body):
    storage.save_settings(body)
    return {"settings": storage.public_settings()}


def api_pick_folder(body):
    start = body.get("initial") or storage.load_settings()["output_folder"]
    code = ("import sys, tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            "print(filedialog.askdirectory(initialdir=sys.argv[1], title='Choose where resumes are saved') or '')")
    try:
        out = subprocess.run([sys.executable, "-c", code, start], capture_output=True,
                             text=True, timeout=600)
    except Exception as e:
        raise ApiError(f"Folder picker unavailable ({e}). Type the path instead.")
    path = out.stdout.strip()
    return {"path": str(Path(path)) if path else ""}


def api_open_folder(body):
    folder = Path(body.get("path") or storage.load_settings()["output_folder"])
    if folder.is_file():
        folder = folder.parent
    if not folder.is_dir():
        raise ApiError("Folder does not exist yet.")
    if sys.platform.startswith("win"):
        os.startfile(str(folder))  # noqa: S606 (local, user's own folder)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])
    return {"ok": True}


def api_profile_extract(body):
    src = to_source(body.get("file"), body.get("text", ""))
    if not src:
        raise ApiError("Upload a resume file or paste its text.")
    return {"profile": llm.extract_profile(storage.load_settings(), src)}


def api_profile_save(body):
    p = body.get("profile")
    if not isinstance(p, dict) or not p.get("name"):
        raise ApiError("Profile must be a JSON object with at least a name.")
    storage.save_profile(p)
    return {"profile": storage.load_profile()}


def api_profile_preview(body):
    p = body.get("profile") or storage.load_profile()
    s = storage.load_settings()
    pdf, pages = render.render(p, float(s["font_size"]))
    storage.write_preview("profile", pdf)
    return {"pages": pages, "url": f"/api/preview?id=profile&v={datetime.now().timestamp()}"}


def api_job_analyze(body):
    settings = storage.load_settings()
    profile = storage.load_profile()
    if not profile:
        raise ApiError("Set up your master profile first (Profile tab).")
    listing = to_source(body.get("file"), body.get("text", ""))
    if not listing:
        raise ApiError("Paste the job listing or attach a file.")
    analysis = llm.analyze(settings, profile, listing, body.get("notes", ""))
    lim = int(analysis.get("listing_page_limit") or 0)
    job = {"id": storage.new_job_id(), "created": datetime.now().isoformat(timespec="seconds"),
           "stage": "questions", "listing": listing, "notes": body.get("notes", ""),
           "analysis": analysis, "answers": {},
           "max_pages": lim if lim in (1, 2) else int(settings["max_pages"])}
    storage.save_job(job)
    return {"job": _job_view(job)}


def api_job_tailor(body):
    settings = storage.load_settings()
    job = storage.load_job(body["job_id"])
    answers = {k: str(v) for k, v in (body.get("answers") or {}).items()}
    job["answers"] = answers
    job["instructions"] = body.get("instructions", "")
    job["max_pages"] = int(body.get("max_pages") or job.get("max_pages") or settings["max_pages"])

    profile = storage.load_profile()
    # Qualification/metric answers become confirmed facts (F lines) the model
    # can cite. They always apply to this job; saved to the master profile
    # only if the user ticked the box.
    new_facts = []
    for q in job["analysis"].get("questions") or []:
        a = answers.get(q["id"], "").strip()
        if a and q["type"] in ("qualification", "metric"):
            new_facts.append({"text": f"{q['question']} → {a}",
                              "added": datetime.now().strftime("%Y-%m-%d"),
                              "context": f"{job['analysis'].get('company')} / {job['analysis'].get('role')}"})
    snapshot = copy.deepcopy(profile)
    snapshot.setdefault("facts", []).extend(new_facts)
    if new_facts and body.get("save_facts", True):
        profile.setdefault("facts", []).extend(new_facts)
        storage.save_profile(profile)
        job["facts_added"] = len(new_facts)
    job["profile_snapshot"] = snapshot

    compact = llm.tailor(settings, snapshot, job["listing"], job["analysis"], answers,
                         job["instructions"], job["max_pages"])
    job["history"] = []
    _push_compact(job, compact)
    _render_job(job, settings)
    job["filename"] = storage.suggested_filename(settings, profile, job["analysis"])
    storage.save_job(job)
    return {"job": _job_view(job)}


def api_job_revise(body):
    settings = storage.load_settings()
    job = storage.load_job(body["job_id"])
    fb = (body.get("feedback") or "").strip()
    if not fb:
        raise ApiError("Write what you want changed.")
    if body.get("max_pages"):
        job["max_pages"] = int(body["max_pages"])
    compact = llm.revise(settings, _job_profile(job), job["listing"], job["compact"], fb,
                         job["max_pages"])
    _push_compact(job, compact)
    _render_job(job, settings)
    storage.save_job(job)
    return {"job": _job_view(job)}


def api_job_update(body):
    """Manual edits from the UI: the full compact structure comes back."""
    settings = storage.load_settings()
    job = storage.load_job(body["job_id"])
    compact = body.get("compact")
    if not isinstance(compact, dict):
        raise ApiError("Invalid resume data.")
    # keep the model's notes unless the client sent its own
    compact.setdefault("change_log", job["compact"].get("change_log", []))
    compact.setdefault("warnings", job["compact"].get("warnings", []))
    if body.get("max_pages"):
        job["max_pages"] = int(body["max_pages"])
    _push_compact(job, compact)
    _render_job(job, settings)
    storage.save_job(job)
    return {"job": _job_view(job)}


def api_job_undo(body):
    settings = storage.load_settings()
    job = storage.load_job(body["job_id"])
    if not job.get("history"):
        raise ApiError("Nothing to undo.")
    job["compact"] = job["history"].pop()
    _render_job(job, settings)
    storage.save_job(job)
    return {"job": _job_view(job)}


def api_job_save(body):
    settings = storage.load_settings()
    job = storage.load_job(body["job_id"])
    folder = body.get("folder") or settings["output_folder"]
    filename = body.get("filename") or job.get("filename") or "Resume.pdf"
    path = storage.write_output(folder, filename, storage.read_preview(job["id"]),
                                overwrite=bool(body.get("overwrite")))
    job["saved_path"] = str(path)
    job["filename"] = filename
    job["stage"] = "saved"
    storage.save_job(job)
    return {"path": str(path), "job": _job_view(job)}


def api_job_load(body):
    return {"job": _job_view(storage.load_job(body["job_id"]))}


def api_job_delete(body):
    storage.delete_job(body["job_id"])
    return {"jobs": storage.list_jobs()}


ROUTES = {
    "/api/state": api_state, "/api/settings": api_settings,
    "/api/pick-folder": api_pick_folder, "/api/open-folder": api_open_folder,
    "/api/profile/extract": api_profile_extract, "/api/profile/save": api_profile_save,
    "/api/profile/preview": api_profile_preview,
    "/api/job/analyze": api_job_analyze, "/api/job/tailor": api_job_tailor,
    "/api/job/revise": api_job_revise, "/api/job/update": api_job_update,
    "/api/job/undo": api_job_undo, "/api/job/save": api_job_save,
    "/api/job/load": api_job_load, "/api/job/delete": api_job_delete,
}


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "ResumeBuilder/1.0"

    def log_message(self, fmt, *args):  # quiet console: only log failures
        if len(args) >= 2 and str(args[1]) not in ("200", "304"):
            sys.stderr.write("%s\n" % (fmt % args))

    def _host_ok(self) -> bool:
        # Blocks DNS-rebinding: only accept requests addressed to localhost.
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/preview":
            jid = parse_qs(url.query).get("id", [""])[0]
            try:
                pdf = storage.read_preview(jid)
            except (FileNotFoundError, ValueError):
                return self._send(404, b"not found", "text/plain")
            return self._send(200, pdf, "application/pdf",
                              {"Content-Disposition": 'inline; filename="preview.pdf"'})
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        # Custom header + same-host check: other websites can't call this API.
        if not self._host_ok() or self.headers.get(CSRF_HEADER) != "1":
            return self._json(403, {"error": "forbidden"})
        handler = ROUTES.get(urlparse(self.path).path)
        if not handler:
            return self._json(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            self._json(200, handler(body))
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except llm.LLMError as e:
            self._json(502, {"error": str(e)})
        except FileNotFoundError:
            self._json(404, {"error": "Not found (it may have been deleted)."})
        except (ValueError, KeyError) as e:
            self._json(400, {"error": f"Bad request: {e}"})
        except Exception as e:  # keep the server alive; show the error in the UI
            traceback.print_exc()
            self._json(500, {"error": f"{type(e).__name__}: {e}"})


def main():
    port = PORT
    for attempt in range(10):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            port += 1
    else:
        sys.exit("No free port found.")
    url = f"http://127.0.0.1:{port}/"
    print(f"Resume Builder running at {url}  (close this window to stop)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
