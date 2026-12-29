from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class ArbeitnowScraper(BaseScraper):
    """
    Arbeitnow authentic free public job board API.
    Provides fresh European, Visa-Sponsored, and Worldwide Remote tech jobs updated hourly.
    """
    def __init__(self):
        super().__init__(name="arbeitnow")
        self.endpoint = "https://www.arbeitnow.com/api/job-board-api"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        # Scrape pages 1..3 + visa_sponsorship feed for strong fresh coverage
        urls = [f"{self.endpoint}?page={p}" for p in (1, 2, 3)] + [f"{self.endpoint}?visa_sponsorship=true"]
        for url in urls:
            try:
                response = self.safe_get(url, headers={"Accept": "application/json"}, timeout=14)
                if not response or response.status_code != 200:
                    continue

                items = response.json().get("data", [])
                for item in items:
                    title = (item.get("title") or "").strip()
                    company = (item.get("company_name") or "Unknown").strip()
                    apply_url = item.get("url", "")
                    ext_id = item.get("slug") or apply_url
                    if not title or not ext_id or ext_id in seen_ids:
                        continue
                    seen_ids.add(ext_id)

                    created_epoch = item.get("created_at")
                    is_fresh, age_hours = self.is_posted_under_24h(created_epoch, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not is_fresh:
                        continue

                    clean_desc = self.clean_html(item.get("description", ""))
                    location = item.get("location", "") or "Worldwide Remote"
                    is_remote = bool(item.get("remote", False))
                    tags_list = item.get("tags", [])
                    tags_str = ", ".join(tags_list) if isinstance(tags_list, list) else str(tags_list)

                    if not self.is_role_match(title, clean_desc, tags_str, target_roles):
                        continue
                    if not self.is_remote_eligible(location, is_remote, title, clean_desc, target_locations):
                        continue

                    results.append({
                        "source": self.name,
                        "external_id": ext_id,
                        "title": title,
                        "company": company,
                        "location": f"{location} (Remote)" if is_remote and "remote" not in location.lower() else location,
                        "is_remote": is_remote,
                        "salary": "Competitive / Disclosed in JD",
                        "apply_url": apply_url,
                        "description": clean_desc,
                        "tags": tags_str,
                        "posted_at": str(created_epoch),
                        "age_hours": age_hours
                    })
            except Exception as e:
                print(f"[ArbeitnowScraper] Error fetching {url}: {e}")

        return results
