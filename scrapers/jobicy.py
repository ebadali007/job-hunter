from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class JobicyScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="jobicy")
        self.endpoint = "https://jobicy.com/api/jobs"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        param_sets = [
            {"count": 50, "tag": "react"},
            {"count": 50, "tag": "frontend"},
            {"count": 50, "tag": "wordpress"},
            {"count": 50, "tag": "javascript"},
            {"count": 50, "tag": "typescript"},
            {"count": 50, "industry": "dev"},
            {"count": 50, "geo": "pakistan"},
            {"count": 50, "geo": "anywhere"},
        ]

        for params in param_sets:
            try:
                response = self.safe_get(self.endpoint, params=params, headers={"Accept": "application/json"}, timeout=12)
                if not response or response.status_code != 200:
                    continue

                jobs = response.json().get("jobs", [])
                for item in jobs:
                    apply_url = item.get("url", "")
                    ext_id = str(item.get("id", "")) or apply_url
                    if not ext_id or ext_id in seen_ids:
                        continue
                    seen_ids.add(ext_id)

                    pub_date = item.get("pubDate", "")
                    is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not is_fresh:
                        continue

                    title = (item.get("jobTitle") or "").strip()
                    company = (item.get("companyName") or "Unknown").strip()
                    location = item.get("jobGeo", "") or "Worldwide Remote"
                    clean_desc = self.clean_html(item.get("jobDescription", ""))

                    if not self.is_role_match(title, clean_desc, "", target_roles):
                        continue
                    if not self.is_remote_eligible(location, True, title, clean_desc, target_locations):
                        continue

                    min_sal = item.get("annualSalaryMin")
                    max_sal = item.get("annualSalaryMax")
                    cur = item.get("salaryCurrency", "USD")
                    if min_sal and max_sal:
                        salary = f"{cur} {min_sal:,} - {max_sal:,}"
                    elif min_sal:
                        salary = f"{cur} {min_sal:,}+"
                    else:
                        salary = "Competitive / Disclosed in JD"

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
                        "tags": "software-engineering, remote",
                        "posted_at": pub_date,
                        "age_hours": age_hours
                    })
            except Exception as e:
                print(f"[JobicyScraper] Error fetching jobs ({params}): {e}")

        return results
