"""Local storage: settings, master profile, and per-job history, all as JSON
under ./data next to the app."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DATA = APP_DIR / "data"
HISTORY = DATA / "history"
SEED_PROFILE = APP_DIR / "seed" / "profile.json"

DEFAULT_SETTINGS = {
    "api_key": "",
    "model": "claude-opus-5-5",
    "effort": "high",
    "output_folder": str(Path.home() / "Documents" / "Resumes"),
    "max_pages": 2,
    "font_size": 10.0,
    "min_font_size": 9.5,
    "max_questions": 8,
    "filename_pattern": "{name}_{company}_{role}",
}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# Settings ------------------------------------------------------------------
def load_settings() -> dict:
    return {**DEFAULT_SETTINGS, **_read(DATA / "settings.json", {})}


def save_settings(new: dict) -> dict:
    cur = load_settings()
    for k, v in new.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "api_key" and (v is None or v == "" or "•" in str(v)):
            continue  # blank or masked value = keep existing key
        cur[k] = type(DEFAULT_SETTINGS[k])(v) if DEFAULT_SETTINGS[k] is not None else v
    _write(DATA / "settings.json", cur)
    return cur


def public_settings() -> dict:
    s = load_settings()
    key = s.get("api_key") or ""
    s["api_key"] = ("•" * 8 + key[-4:]) if key else ""
    s["has_api_key"] = bool(key)
    return s


# Profile -------------------------------------------------------------------
def load_profile() -> dict | None:
    p = DATA / "profile.json"
    if not p.exists() and SEED_PROFILE.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        shutil.copy(SEED_PROFILE, p)
    return _read(p, None)


def save_profile(profile: dict) -> None:
    profile.setdefault("facts", [])
    profile.setdefault("extra_sections", [])
    old = DATA / "profile.json"
    if old.exists():  # keep one backup of the previous version
        shutil.copy(old, DATA / "profile.backup.json")
    _write(DATA / "profile.json", profile)


# Jobs ----------------------------------------------------------------------
def new_job_id(company_hint: str = "") -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def job_dir(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9A-Za-z\-]+", job_id or ""):
        raise ValueError("bad job id")
    return HISTORY / job_id


def save_job(job: dict) -> None:
    _write(job_dir(job["id"]) / "job.json", job)


def load_job(job_id: str) -> dict:
    job = _read(job_dir(job_id) / "job.json", None)
    if job is None:
        raise FileNotFoundError(job_id)
    return job


def write_preview(job_id: str, pdf: bytes) -> None:
    d = job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "preview.pdf").write_bytes(pdf)


def read_preview(job_id: str) -> bytes:
    return (job_dir(job_id) / "preview.pdf").read_bytes()


def list_jobs() -> list[dict]:
    out = []
    if HISTORY.exists():
        for d in sorted(HISTORY.iterdir(), reverse=True):
            j = _read(d / "job.json", None)
            if j:
                out.append({"id": j["id"], "created": j.get("created"),
                            "company": (j.get("analysis") or {}).get("company", ""),
                            "role": (j.get("analysis") or {}).get("role", ""),
                            "stage": j.get("stage"), "saved_path": j.get("saved_path")})
    return out


def delete_job(job_id: str) -> None:
    shutil.rmtree(job_dir(job_id), ignore_errors=True)


# Output --------------------------------------------------------------------
def safe_filename(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    text = re.sub(r"\s+", "_", text.strip())
    text = re.sub(r"_+", "_", text).strip("._")
    return text[:120] or "Resume"


def suggested_filename(settings: dict, profile: dict, analysis: dict) -> str:
    pattern = settings.get("filename_pattern") or DEFAULT_SETTINGS["filename_pattern"]
    vals = {"name": (profile.get("name") or "Resume").replace(".", ""),
            "company": analysis.get("company") or "Company",
            "role": analysis.get("role") or "Role",
            "date": datetime.now().strftime("%Y-%m-%d")}
    try:
        name = pattern.format(**vals)
    except (KeyError, IndexError, ValueError):
        name = DEFAULT_SETTINGS["filename_pattern"].format(**vals)
    return safe_filename(name) + ".pdf"


def write_output(folder: str, filename: str, pdf: bytes, overwrite: bool = False) -> Path:
    d = Path(folder).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    name = safe_filename(filename[:-4] if filename.lower().endswith(".pdf") else filename)
    path = d / f"{name}.pdf"
    n = 2
    while path.exists() and not overwrite:
        path = d / f"{name}_{n}.pdf"
        n += 1
    path.write_bytes(pdf)
    return path
