from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class HimalayasScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="himalayas")
        self.endpoint = "https://himalayas.app/jobs/api"
        self.search_endpoint = "https://himalayas.app/jobs/api/search"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"Accept": "application/json"}
        results: List[Dict[str, Any]] = []
        seen_ids = set()

        try:
            jobs = []
            # 1. Targeted Worldwide Remote keyword searches across pages 1-2 in parallel
            queries = ("frontend", "react", "nextjs", "typescript", "wordpress", "javascript", "web developer", "full stack")

            def _search_query(query: str) -> List[Dict[str, Any]]:
                out: List[Dict[str, Any]] = []
                q_enc = quote(query)
                for page in (1, 2):
                    resp = self.safe_get(
                        f"{self.search_endpoint}?q={q_enc}&worldwide=true&page={page}",
                        headers=headers,
                        timeout=10,
                        retries=1,
                    )
                    if not resp or resp.status_code != 200:
                        break
                    batch = resp.json().get("jobs", [])
                    if not batch:
                        break
                    out.extend(batch)
                    if len(batch) < 20:
                        break
                return out

            def _search_pk(page: int) -> List[Dict[str, Any]]:
                resp = self.safe_get(
                    f"{self.search_endpoint}?country=PK&page={page}",
                    headers=headers,
                    timeout=10,
                    retries=1,
                )
                return resp.json().get("jobs", []) if resp and resp.status_code == 200 else []

            def _search_general(query: str) -> List[Dict[str, Any]]:
                resp = self.safe_get(
                    f"{self.search_endpoint}?q={quote(query)}&page=1",
                    headers=headers,
                    timeout=10,
                    retries=1,
                )
                return resp.json().get("jobs", []) if resp and resp.status_code == 200 else []

            with ThreadPoolExecutor(max_workers=6) as pool:
                for batch in pool.map(_search_pk, (1, 2, 3)):
                    jobs.extend(batch)
                for batch in pool.map(_search_query, queries):
                    jobs.extend(batch)
                for batch in pool.map(_search_general, ("frontend", "react", "wordpress", "typescript", "Pakistan")):
                    jobs.extend(batch)

            # 2. General newest feed pagination (top 100 newest, stops early once older than MAX_JOB_AGE_HOURS)
            for offset in range(0, 100, 20):
                response = self.safe_get(f"{self.endpoint}?limit=20&offset={offset}", headers=headers, timeout=10, retries=1)
                if not response or response.status_code != 200:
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
                title = (item.get("title") or "").strip()
                company = (item.get("companyName") or "Unknown").strip()
                apply_url = item.get("applicationLink") or f"https://himalayas.app/companies/{item.get('companySlug')}/jobs/{item.get('guid')}"
                ext_id = str(item.get("guid") or apply_url)
                if not title or not ext_id or ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                pub_epoch = item.get("pubDate")
                is_fresh, age_hours = self.is_posted_under_24h(pub_epoch, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                loc_restrictions = item.get("locationRestrictions") or []
                if loc_restrictions:
                    lr_lower = " ".join(str(x).lower() for x in loc_restrictions)
                    if not any(g in lr_lower for g in ("worldwide", "global", "anywhere", "international", "all countries", "pakistan", "south asia")):
                        continue
                location = ", ".join(loc_restrictions) if loc_restrictions else "Worldwide Remote"

                tz_restrictions = item.get("timezoneRestrictions") or []
                if tz_restrictions:
                    try:
                        tz_vals = [float(t) for t in tz_restrictions]
                        # Allow UTC+5 (Pakistan) or overlapping EMEA/APAC timezones (UTC+0..+7)
                        if not any(0.0 <= tz <= 7.0 for tz in tz_vals):
                            continue
                    except (TypeError, ValueError):
                        pass

                raw_desc = item.get("description", "")
                clean_desc = self.clean_html(raw_desc)

                if not self.is_role_match(title, clean_desc, "", target_roles):
                    continue
                if not self.is_remote_eligible(location, True, title, clean_desc, target_locations):
                    continue

                min_sal = item.get("minSalary")
                max_sal = item.get("maxSalary")
                cur = item.get("currency", "USD")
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
                    "tags": ", ".join(item.get("categories") or []) or "software-engineering, remote",
                    "posted_at": str(pub_epoch),
                    "age_hours": age_hours
                })
        except Exception as e:
            print(f"[HimalayasScraper] Error: {e}")

        return results
