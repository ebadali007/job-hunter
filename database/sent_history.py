import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Set
from urllib.parse import urlparse

from config.settings import settings


def _normalize_text(val: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (val or "").lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def _normalize_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        # Strip query params & fragments (e.g. utm_source) and trailing slash
        netloc = parsed.netloc.lower().replace("www.", "")
        path = parsed.path.rstrip("/").lower()
        return f"{netloc}{path}"
    except Exception:
        return url.strip().lower().rstrip("/")


class SentHistory:
    """
    Persistent zero-duplicate registry stored in data/sent_jobs.json.
    Tracked in Git so GitHub Actions daily runs never email the same job twice.
    """

    def __init__(self, path: Path = None):
        self.path = path or (settings.DATA_DIR / "sent_jobs.json")
        self.data = self._load()
        self._rebuild_indexes()

    def _load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                    if isinstance(parsed, dict) and isinstance(parsed.get("jobs"), list):
                        return parsed
            except Exception as e:
                print(f"[SentHistory] Warning reading {self.path}: {e}")
        return {"version": 1, "jobs": []}

    def _rebuild_indexes(self):
        self.url_keys: Set[str] = set()
        self.tc_keys: Set[str] = set()
        self.ext_keys: Set[str] = set()
        for entry in self.data.get("jobs", []):
            if entry.get("url_key"):
                self.url_keys.add(entry["url_key"])
            if entry.get("tc_key"):
                self.tc_keys.add(entry["tc_key"])
            if entry.get("ext_key"):
                self.ext_keys.add(entry["ext_key"])

    def _keys_for(self, job: Dict[str, Any]):
        url_key = _normalize_url(job.get("apply_url", ""))
        tc_key = f"{_normalize_text(job.get('company', ''))}||{_normalize_text(job.get('title', ''))}"
        source = (job.get("source") or "").strip().lower()
        ext_id = str(job.get("external_id") or "").strip().lower()
        ext_key = f"{source}||{ext_id}" if source and ext_id else ""
        return url_key, tc_key, ext_key

    def is_already_sent(self, job: Dict[str, Any]) -> bool:
        url_key, tc_key, ext_key = self._keys_for(job)
        if url_key and url_key in self.url_keys:
            return True
        if tc_key and tc_key != "||" and tc_key in self.tc_keys:
            return True
        if ext_key and ext_key in self.ext_keys:
            return True
        return False

    def mark_sent(self, jobs: List[Dict[str, Any]]):
        if not jobs:
            return
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        added = 0
        for job in jobs:
            url_key, tc_key, ext_key = self._keys_for(job)
            if self.is_already_sent(job):
                continue
            self.data["jobs"].append({
                "title": job.get("title", ""),
                "company": job.get("company", ""),
                "source": job.get("source", ""),
                "apply_url": job.get("apply_url", ""),
                "match_score": int(job.get("match_score", 0)),
                "sent_at": now_iso,
                "url_key": url_key,
                "tc_key": tc_key,
                "ext_key": ext_key,
            })
            if url_key:
                self.url_keys.add(url_key)
            if tc_key:
                self.tc_keys.add(tc_key)
            if ext_key:
                self.ext_keys.add(ext_key)
            added += 1

        if added > 0:
            self.save()

    def hours_since_last_send(self) -> float:
        """Hours since the most recent emailed batch (9999 if none)."""
        latest = None
        for entry in self.data.get("jobs", []):
            try:
                dt = datetime.strptime(entry.get("sent_at", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if latest is None or dt > latest:
                latest = dt
        if latest is None:
            return 9999.0
        return (datetime.now(timezone.utc) - latest).total_seconds() / 3600.0

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
