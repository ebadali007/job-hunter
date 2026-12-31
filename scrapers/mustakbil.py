import json
import re
from bs4 import BeautifulSoup
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urljoin
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class MustakbilScraper(BaseScraper):
    """
    100% FREE Pakistan Remote & Tech Job Scraper (Mustakbil.com).
    Scans Online/Remote, Computer Software, and IT categories in Pakistan,
    pre-filters for Remote + fresh + role fit, and verifies exact <24h
    JobPosting JSON-LD timestamps from detail pages.
    """

    BASE_URL = "https://www.mustakbil.com"
    CATEGORY_PATHS = [
        "/jobs/pakistan/online",
        "/jobs/pakistan/computer-software",
        "/jobs/pakistan/information-technology",
    ]

    def __init__(self):
        super().__init__(name="mustakbil")

    @staticmethod
    def _extract_card_candidates(html_text: str) -> List[Dict[str, str]]:
        """Extract unique job links and visible card metadata from Mustakbil listing HTML."""
        soup = BeautifulSoup(html_text, "html.parser")
        seen_urls = set()
        candidates: List[Dict[str, str]] = []

        for anchor in soup.find_all("a", href=re.compile(r"^/jobs/job/\d+")):
            rel_href = (anchor.get("href") or "").split("?")[0]
            if not rel_href or rel_href in seen_urls:
                continue
            link_text = anchor.get_text(" ", strip=True)
            if not link_text or link_text.lower() in ("view job", "apply now", "apply"):
                continue

            seen_urls.add(rel_href)
            card = anchor.find_parent("div")
            for _ in range(4):
                if card and card.parent and len(card.get_text(" ", strip=True)) < 140:
                    # Only walk up if parent doesn't wrap multiple distinct job cards
                    distinct_hrefs = {
                        (a.get("href") or "").split("?")[0]
                        for a in card.parent.find_all("a", href=re.compile(r"^/jobs/job/\d+"))
                    }
                    if len(distinct_hrefs) > 1:
                        break
                    card = card.parent

            card_text = card.get_text(" | ", strip=True) if card else link_text
            candidates.append({
                "url": f"{MustakbilScraper.BASE_URL}{rel_href}",
                "ext_id": rel_href.rstrip("/").split("/")[-1],
                "title": link_text,
                "card_text": card_text,
            })

        return candidates

    @staticmethod
    def _extract_posted_hint(card_text: str) -> Optional[str]:
        m = re.search(r"Posted\s*\|\s*([^|]+)", card_text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        m2 = re.search(r"\b(\d+\s*(?:minutes?|hours?|days?|weeks?|months?)\s*ago|just now|today|yesterday)\b", card_text, re.IGNORECASE)
        return m2.group(1).strip() if m2 else None

    @staticmethod
    def _parse_job_detail(html_text: str) -> Dict[str, Any]:
        """Parse Schema.org JobPosting JSON-LD (if present) and HTML description."""
        soup = BeautifulSoup(html_text, "html.parser")
        posting: Dict[str, Any] = {}

        for script in soup.find_all("script", type="application/ld+json"):
            raw = script.string or ""
            if not raw.strip():
                continue
            try:
                data = json.loads(raw)
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict) and item.get("@type") == "JobPosting":
                        posting = item
                        break
                if posting:
                    break
            except Exception:
                continue

        return posting

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        for path in self.CATEGORY_PATHS:
            resp = self.safe_get(urljoin(self.BASE_URL, path), timeout=12, retries=1)
            if not resp or resp.status_code != 200:
                continue

            for cand in self._extract_card_candidates(resp.text):
                ext_id = f"mkb_{cand['ext_id']}"
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                card_lower = cand["card_text"].lower()
                title = cand["title"].strip()

                # User wants Pakistan REMOTE jobs; skip non-remote on-site Pakistani cards fast
                is_card_remote = any(
                    r in card_lower for r in ("remote", "anywhere in pakistan", "work from home", "telecommute")
                )
                if not is_card_remote:
                    continue

                # Pre-screen age from card before downloading detail page
                posted_hint = self._extract_posted_hint(cand["card_text"])
                if posted_hint:
                    hint_fresh, _ = self.is_posted_under_24h(posted_hint, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not hint_fresh:
                        continue

                # Quick pre-filter on obvious non-engineering titles before fetching detail HTML
                if not any(
                    kw in f"{title} {card_lower}".lower()
                    for kw in ("developer", "engineer", "frontend", "front-end", "react", "next", "wordpress", "typescript", "javascript", "full stack", "full-stack", "software", "web", "php", "cms")
                ):
                    continue

                # Fetch full detail page for exact datePosted + full JD
                det_resp = self.safe_get(cand["url"], timeout=10, retries=1)
                if not det_resp or det_resp.status_code != 200:
                    continue

                posting = self._parse_job_detail(det_resp.text)
                date_posted = posting.get("datePosted") or posted_hint
                is_fresh, age_hours = self.is_posted_under_24h(date_posted, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                title_final = (posting.get("title") or title).strip()
                org = posting.get("hiringOrganization") or {}
                company = (org.get("name") if isinstance(org, dict) else "") or "Pakistan Employer"
                if company == "Pakistan Employer" and "|" in cand["card_text"]:
                    parts = [p.strip() for p in cand["card_text"].split("|") if p.strip()]
                    if len(parts) >= 2:
                        company = parts[1][:60]

                loc_type = str(posting.get("jobLocationType") or "").upper()
                is_remote = loc_type == "TELECOMMUTE" or is_card_remote

                raw_desc = posting.get("description") or ""
                clean_desc = self.clean_html(raw_desc) if raw_desc else self.clean_html(cand["card_text"])
                location = "Pakistan (Remote)"

                if not self.is_role_match(title_final, clean_desc, "pakistan, remote, web", target_roles):
                    continue
                if not self.is_remote_eligible(location, is_remote, title_final, clean_desc, target_locations):
                    continue

                results.append({
                    "source": self.name,
                    "external_id": ext_id,
                    "title": title_final,
                    "company": company,
                    "location": location,
                    "is_remote": True,
                    "salary": "Competitive (PKR / USD)",
                    "apply_url": cand["url"],
                    "description": clean_desc or title_final,
                    "tags": "pakistan, remote, tech",
                    "posted_at": str(date_posted),
                    "age_hours": age_hours,
                })

        return results
