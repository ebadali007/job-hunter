import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any, Tuple
from bs4 import BeautifulSoup
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class WorkableDirectScraper(BaseScraper):
    """
    100% FREE Direct Workable ATS Scraper.
    Covers Pakistan software houses & Pakistan-focused remote recruiting boards
    plus Worldwide Remote WordPress/Engineering companies on Workable.
    """

    BOARDS: List[Tuple[str, str]] = [
        ("pavago", "Pavago"),
        ("devsinc-17", "Devsinc"),
        ("remotebase", "Remotebase"),
        ("awesomemotive", "Awesome Motive"),
    ]

    def __init__(self):
        super().__init__(name="workable_direct")

    def _fetch_job_description(self, slug: str, shortcode: str, fallback_url: str) -> Tuple[str, str, bool]:
        """Try Workable v2 detail JSON first, falling back to public job page HTML."""
        if shortcode:
            v2_url = f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{shortcode}"
            resp = self.safe_get(v2_url, headers={"Accept": "application/json"}, timeout=8, retries=0)
            if resp and resp.status_code == 200:
                try:
                    data = resp.json()
                    desc_html = f"{data.get('description') or ''} {data.get('requirements') or ''}"
                    pub = str(data.get("published") or "")
                    is_rem = bool(data.get("remote")) or str(data.get("workplace") or "").lower() == "remote"
                    return self.clean_html(desc_html), pub, is_rem
                except Exception:
                    pass

        if fallback_url:
            page_resp = self.safe_get(fallback_url, timeout=8, retries=0)
            if page_resp and page_resp.status_code == 200:
                soup = BeautifulSoup(page_resp.text, "html.parser")
                for sc in soup.find_all("script", type="application/ld+json"):
                    try:
                        ld = json.loads(sc.string or "{}")
                        if isinstance(ld, dict) and ld.get("@type") == "JobPosting":
                            desc = self.clean_html(ld.get("description") or "")
                            pub = str(ld.get("datePosted") or "")
                            is_rem = str(ld.get("jobLocationType") or "").upper() == "TELECOMMUTE"
                            return desc, pub, is_rem
                    except Exception:
                        continue
                meta = soup.find("meta", attrs={"name": "description"})
                if meta and meta.get("content"):
                    return meta["content"].strip(), "", False
        return "", "", False

    def _fetch_board(self, slug: str, company_name: str, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        board_results: List[Dict[str, Any]] = []
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
        resp = self.safe_get(url, headers={"Accept": "application/json"}, timeout=12, retries=1)
        if not resp or resp.status_code != 200:
            return board_results

        try:
            jobs = resp.json().get("jobs", [])
        except Exception:
            return board_results

        seen_shortcodes = set()
        for item in jobs:
            title = (item.get("title") or "").strip()
            apply_url = (item.get("application_url") or item.get("url") or item.get("shortlink") or "").strip()
            shortcode = (item.get("shortcode") or "").strip()
            if not title or not apply_url:
                continue

            pub_raw = item.get("published_on") or item.get("created_at") or ""
            is_fresh, age_hours = self.is_posted_under_24h(pub_raw, max_hours=settings.MAX_JOB_AGE_HOURS)
            if not is_fresh:
                continue

            country = (item.get("country") or "").strip()
            city = (item.get("city") or "").strip()
            telecommuting = bool(item.get("telecommuting", False))

            # Construct location string accurately from Workable structured geo fields
            loc_parts = [p for p in (city, country) if p]
            location = ", ".join(loc_parts) if loc_parts else "Worldwide Remote"
            if telecommuting and "remote" not in location.lower():
                location = f"{location} (Remote)"

            # Deduplicate multi-country mirror listings (prefer Pakistan entry if mirrored)
            dedup_id = shortcode or apply_url
            if dedup_id in seen_shortcodes and "pakistan" not in location.lower():
                continue

            # Pre-check title + geo before extra detail HTTP calls so non-dev / US/Mexico-only items skip fast
            if not re.search(
                r"\b(engineer|developer|programmer|frontend|front-end|front end|web|software|react|next\.js|nextjs|wordpress|woocommerce|fullstack|full-stack|full stack|typescript|javascript|coder|cms|php)\b",
                title,
                re.IGNORECASE,
            ):
                continue

            if country and not any(
                ok in country.lower() for ok in ("pakistan", "worldwide", "anywhere", "global")
            ):
                if not self.is_remote_eligible(location, telecommuting, title, "", target_locations):
                    continue

            # Fetch detailed description + precise published timestamp if available
            detail_url = (item.get("url") or item.get("shortlink") or apply_url).replace("/apply", "")
            clean_desc, det_pub, det_remote = self._fetch_job_description(slug, shortcode, detail_url)
            if det_pub:
                det_fresh, det_age = self.is_posted_under_24h(det_pub, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not det_fresh:
                    continue
                age_hours = det_age
                pub_raw = det_pub

            is_remote = telecommuting or det_remote or any(
                r in f"{title} {location}".lower() for r in ("remote", "anywhere", "worldwide")
            )
            dept = (item.get("department") or "").strip()
            tags_str = ", ".join(t for t in (dept, country, "workable") if t)
            desc_final = clean_desc or f"{title} at {company_name}. Department: {dept}. Location: {location}."

            if not self.is_role_match(title, desc_final, tags_str, target_roles):
                continue
            if not self.is_remote_eligible(location, is_remote, title, desc_final, target_locations):
                continue

            seen_shortcodes.add(dedup_id)
            board_results.append({
                "source": self.name,
                "external_id": f"wkb_{slug}_{dedup_id}",
                "title": title,
                "company": company_name,
                "location": location,
                "is_remote": is_remote,
                "salary": "Competitive / Direct ATS",
                "apply_url": apply_url,
                "description": desc_final,
                "tags": tags_str,
                "posted_at": str(pub_raw),
                "age_hours": age_hours,
            })

        return board_results

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(self._fetch_board, slug, comp, target_roles, target_locations)
                for slug, comp in self.BOARDS
            ]
            for fut in as_completed(futures):
                try:
                    results.extend(fut.result())
                except Exception:
                    continue
        return results
