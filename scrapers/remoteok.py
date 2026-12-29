from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class RemoteOKScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="remoteok")
        self.endpoint = "https://remoteok.com/api"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []

        try:
            response = self.safe_get(self.endpoint, headers={"Accept": "application/json"}, timeout=12)
            if not response or response.status_code != 200:
                return results

            data = response.json()
            job_items = [j for j in data if isinstance(j, dict) and "position" in j]

            for item in job_items:
                date_val = item.get("epoch") or item.get("date", "")
                is_fresh, age_hours = self.is_posted_under_24h(date_val, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                title = (item.get("position") or "").strip()
                company = (item.get("company") or "Unknown").strip()
                location = item.get("location", "") or "Worldwide Remote"
                tags_list = item.get("tags", [])
                tags_str = ", ".join(tags_list) if isinstance(tags_list, list) else str(tags_list)
                clean_desc = self.clean_html(item.get("description", ""))

                if not self.is_role_match(title, clean_desc, tags_str, target_roles):
                    continue
                if not self.is_remote_eligible(location, True, title, clean_desc, target_locations):
                    continue

                min_sal = item.get("salary_min")
                max_sal = item.get("salary_max")
                if min_sal and max_sal:
                    salary = f"${min_sal:,} - ${max_sal:,} USD"
                elif min_sal:
                    salary = f"${min_sal:,}+ USD"
                else:
                    salary = "Competitive / Disclosed in Interview"

                url = item.get("url", "")
                apply_url = f"https://remoteok.com{url}" if url and not url.startswith("http") else (url or item.get("apply_url", ""))
                ext_id = str(item.get("id", "")) or apply_url

                results.append({
                    "source": self.name,
                    "external_id": ext_id,
                    "title": title,
                    "company": company,
                    "location": location,
                    "is_remote": True,
                    "salary": salary,
                    "apply_url": apply_url,
                    "description": clean_desc,
                    "tags": tags_str,
                    "posted_at": str(item.get("date", "")),
                    "age_hours": age_hours
                })
        except Exception as e:
            print(f"[RemoteOKScraper] Error fetching jobs: {e}")

        return results
