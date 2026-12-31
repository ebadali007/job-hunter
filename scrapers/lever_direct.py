import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings


class LeverDirectScraper(BaseScraper):
    """
    100% FREE Direct Company ATS Scraper (Lever Public Postings API).
    Every link goes directly to the company's official jobs.lever.co application form
    — zero paywall, zero middleman, zero account required.
    """

    BOARDS = [
        ("palantir", "Palantir"),
        ("swile", "Swile"),
        ("blablacar", "BlaBlaCar"),
        ("binance", "Binance"),
        ("kinsta", "Kinsta"),
        ("toptal", "Toptal"),
    ]

    def __init__(self):
        super().__init__(name="lever_direct")

    def _fetch_board(self, slug: str, company_name: str, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        board_results: List[Dict[str, Any]] = []
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/json"}
        try:
            url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
            resp = self.safe_get(url, headers={"Accept": "application/json"}, timeout=10, retries=1)
            if not resp or resp.status_code != 200:
                return board_results

            items = resp.json()
            if not isinstance(items, list):
                return board_results

            for item in items:
                title = (item.get("text") or "").strip()
                apply_url = (item.get("applyUrl") or item.get("hostedUrl") or "").strip()
                if not title or not apply_url:
                    continue

                pub_ms = item.get("createdAt")
                is_fresh, age_hours = self.is_posted_under_24h(pub_ms, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                cats = item.get("categories") or {}
                location = (cats.get("location") or "Remote").strip()
                workplace = (item.get("workplaceType") or "").lower()
                is_remote = workplace == "remote" or any(
                    k in location.lower() for k in ("remote", "anywhere", "worldwide", "global")
                )
                if is_remote and "remote" not in location.lower():
                    location = f"{location} (Remote)"

                clean_desc = self.clean_html(item.get("description") or item.get("descriptionPlain") or "")
                if not self.is_role_match(title, clean_desc, cats.get("team") or "", target_roles):
                    continue
                if not self.is_remote_eligible(location, is_remote, title, clean_desc, target_locations):
                    continue

                board_results.append({
                    "source": self.name,
                    "external_id": f"lever_{slug}_{item.get('id') or apply_url.split('/')[-1]}",
                    "title": title,
                    "company": company_name,
                    "location": location,
                    "is_remote": is_remote,
                    "salary": "Competitive / Direct Company Portal",
                    "apply_url": apply_url,
                    "description": clean_desc or f"{title} at {company_name}",
                    "tags": "direct-ats, lever, free-apply",
                    "posted_at": str(pub_ms),
                    "age_hours": age_hours,
                })
        except Exception:
            pass
        return board_results

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(self._fetch_board, slug, comp, target_roles, target_locations)
                for slug, comp in self.BOARDS
            ]
            for f in as_completed(futures):
                try:
                    results.extend(f.result())
                except Exception:
                    continue
        return results
