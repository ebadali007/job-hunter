import requests
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class WorkingNomadsScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="workingnomads")
        self.endpoint = "https://www.workingnomads.com/api/exposed_jobs/"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/json"}
        results: List[Dict[str, Any]] = []

        try:
            response = requests.get(self.endpoint, headers=headers, timeout=14)
            if response.status_code != 200:
                return results

            items = response.json()
            if not isinstance(items, list):
                return results

            for item in items:
                category = item.get("category_name", "").lower()
                title = item.get("title", "").strip()
                company = item.get("company_name", "Unknown").strip()
                raw_desc = item.get("description", "")
                clean_desc = self.clean_html(raw_desc)
                location = item.get("location", "") or "Worldwide Remote"
                apply_url = item.get("url", "")
                tags = item.get("tags", "")
                pub_date = item.get("pub_date", "")

                if not apply_url:
                    continue

                # Freshness filter
                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                # Role & Pakistan-remote eligibility
                if not self.is_role_match(title, clean_desc, tags, target_roles):
                    continue
                if not self.is_remote_eligible(location, True, title, clean_desc, target_locations):
                    continue

                ext_id = f"wn_{apply_url.strip('/').split('/')[-1]}"

                results.append({
                    "source": self.name,
                    "external_id": ext_id,
                    "title": title,
                    "company": company,
                    "location": location,
                    "is_remote": True,
                    "salary": "Competitive / Disclosed in JD",
                    "apply_url": apply_url,
                    "description": clean_desc,
                    "tags": tags,
                    "posted_at": str(pub_date),
                    "age_hours": age_hours
                })
        except Exception as e:
            print(f"[WorkingNomadsScraper] Error fetching jobs: {e}")

        return results
