import requests
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class JobicyScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="jobicy")
        self.endpoint = "https://jobicy.com/api/v2/remote-jobs"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/json"}
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        # Query multiple relevant tags + general feed for broader Frontend/React/WordPress coverage
        param_sets = [
            {"count": 50, "tag": "dev"},
            {"count": 50, "tag": "react"},
            {"count": 50, "tag": "frontend"},
            {"count": 50, "tag": "wordpress"},
            {"count": 50, "tag": "javascript"},
            {"count": 50},
        ]

        for params in param_sets:
            try:
                response = requests.get(self.endpoint, params=params, headers=headers, timeout=12)
                if response.status_code != 200:
                    continue

                data = response.json()
                jobs = data.get("jobs", [])

                for item in jobs:
                    title = item.get("jobTitle", "").strip()
                    company = item.get("companyName", "Unknown").strip()
                    raw_desc = item.get("jobDescription", "")
                    clean_desc = self.clean_html(raw_desc)
                    location = item.get("jobGeo", "") or "Worldwide Remote"
                    apply_url = item.get("url", "")
                    ext_id = str(item.get("id", "")) or apply_url

                    if not ext_id or ext_id in seen_ids:
                        continue
                    seen_ids.add(ext_id)

                    min_sal = item.get("annualSalaryMin")
                    max_sal = item.get("annualSalaryMax")
                    cur = item.get("salaryCurrency", "USD")
                    if min_sal and max_sal:
                        salary = f"{cur} {min_sal:,} - {max_sal:,}"
                    elif min_sal:
                        salary = f"{cur} {min_sal:,}+"
                    else:
                        salary = "Competitive / Disclosed in JD"

                    # Filter by freshness
                    pub_date = item.get("pubDate", "")
                    is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not is_fresh:
                        continue

                    if not self.is_role_match(title, clean_desc, "", target_roles):
                        continue
                    if not self.is_remote_eligible(location, True, title, clean_desc, target_locations):
                        continue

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
