import requests
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class HimalayasScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="himalayas")
        self.endpoint = "https://himalayas.app/jobs/api"
        self.search_endpoint = "https://himalayas.app/jobs/api/search"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/json"}
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        try:
            jobs = []
            # 1. Targeted Worldwide Remote keyword searches (finds Frontend/React/WordPress jobs directly)
            for query in ("frontend", "react", "nextjs", "typescript", "wordpress", "javascript", "web developer", "full stack"):
                try:
                    resp = requests.get(
                        f"{self.search_endpoint}?q={query}&worldwide=true",
                        headers=headers,
                        timeout=12,
                    )
                    if resp.status_code == 200:
                        jobs.extend(resp.json().get("jobs", []))
                except Exception:
                    continue

            # 2. General newest feed pagination (stops early once older than MAX_JOB_AGE_HOURS)
            for offset in range(0, 240, 20):
                response = requests.get(f"{self.endpoint}?limit=20&offset={offset}", headers=headers, timeout=12)
                if response.status_code != 200:
                    break
                batch = response.json().get("jobs", [])
                if not batch:
                    break
                jobs.extend(batch)
                last_pub = batch[-1].get("pubDate")
                still_fresh, _ = self.is_posted_under_24h(last_pub, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not still_fresh:
                    break

            for item in jobs:
                title = item.get("title", "").strip()
                company = item.get("companyName", "Unknown").strip()
                raw_desc = item.get("description", "")
                clean_desc = self.clean_html(raw_desc)

                loc_restrictions = item.get("locationRestrictions") or []
                if loc_restrictions:
                    lr_lower = " ".join(str(x).lower() for x in loc_restrictions)
                    if not any(g in lr_lower for g in ("worldwide", "global", "anywhere", "international", "pakistan", "asia", "apac")):
                        continue
                location = ", ".join(loc_restrictions) if loc_restrictions else "Worldwide Remote"

                tz_restrictions = item.get("timezoneRestrictions") or []
                if tz_restrictions:
                    try:
                        tz_vals = [float(t) for t in tz_restrictions]
                        if 5.0 not in tz_vals:
                            continue
                    except (TypeError, ValueError):
                        pass

                apply_url = item.get("applicationLink") or f"https://himalayas.app/companies/{item.get('companySlug')}/jobs/{item.get('guid')}"
                ext_id = str(item.get("guid") or apply_url)
                if not ext_id or ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                min_sal = item.get("minSalary")
                max_sal = item.get("maxSalary")
                cur = item.get("currency", "USD")
                if min_sal and max_sal:
                    salary = f"{cur} {min_sal:,} - {max_sal:,}"
                elif min_sal:
                    salary = f"{cur} {min_sal:,}+"
                else:
                    salary = "Competitive / Disclosed in JD"

                pub_epoch = item.get("pubDate")
                is_fresh, age_hours = self.is_posted_under_24h(pub_epoch, max_hours=settings.MAX_JOB_AGE_HOURS)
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
                    "tags": ", ".join(item.get("categories") or []) or "software-engineering, remote",
                    "posted_at": str(pub_epoch),
                    "age_hours": age_hours
                })
        except Exception as e:
            print(f"[HimalayasScraper] Error: {e}")

        return results
