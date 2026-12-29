import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class NoDeskScraper(BaseScraper):
    """
    Scraper for NoDesk (nodesk.co) remote jobs.
    Uses public XML feed.
    """
    def __init__(self):
        super().__init__(name="nodesk")
        self.endpoint = "https://nodesk.co/remote-jobs/index.xml"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/xml"}
        results: List[Dict[str, Any]] = []

        try:
            resp = self.safe_get(self.endpoint, headers={"Accept": "application/xml"}, timeout=12)
            if not resp or resp.status_code != 200:
                return results

            soup = BeautifulSoup(resp.text, "xml")
            items = soup.find_all("item")

            for it in items:
                raw_title = it.title.text if it.title else ""
                link = it.link.text if it.link else ""
                pub_date = it.pubDate.text if it.pubDate else ""
                if not link or not raw_title:
                    continue

                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                raw_desc = it.description.text if it.description else ""
                clean_desc = self.clean_html(raw_desc)

                # Title format: "Title at Company"
                title = raw_title
                company = "Unknown"
                if " at " in raw_title:
                    parts = raw_title.split(" at ", 1)
                    title = parts[0].strip()
                    company = parts[1].strip()

                if not self.is_role_match(title, clean_desc, "", target_roles):
                    continue
                if not self.is_remote_eligible("Worldwide Remote", True, title, clean_desc, target_locations):
                    continue

                ext_id = f"nd_{link.strip('/').split('/')[-1]}"

                results.append({
                    "source": self.name,
                    "external_id": ext_id,
                    "title": title,
                    "company": company,
                    "location": "Worldwide Remote",
                    "is_remote": True,
                    "salary": "Competitive / Disclosed in JD",
                    "apply_url": link,
                    "description": clean_desc,
                    "tags": "remote-work, engineering",
                    "posted_at": pub_date,
                    "age_hours": age_hours
                })
        except Exception as e:
            print(f"[NoDeskScraper] Notice: {e}")

        return results
