import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings


class BerlinStartupJobsScraper(BaseScraper):
    """
    Scraper for Berlin Startup Jobs (berlinstartupjobs.com).
    Uses the official engineering RSS feed, which carries a real <pubDate>
    for every job, so the strict < 24h freshness filter can be verified.
    """
    def __init__(self):
        super().__init__(name="berlinstartupjobs")
        self.feed_url = "https://berlinstartupjobs.com/engineering/feed/"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        try:
            resp = self.safe_get(self.feed_url, timeout=15)
            if not resp or resp.status_code != 200:
                if resp:
                    print(f"[BerlinStartupJobsScraper] Feed HTTP {resp.status_code}")
                return results

            soup = BeautifulSoup(resp.content, "xml")
            for item in soup.find_all("item"):
                try:
                    raw_title = (item.title.get_text() if item.title else "").strip()
                    apply_url = (item.link.get_text() if item.link else "").strip()
                    pub_date = (item.pubDate.get_text() if item.pubDate else "").strip()
                    if not raw_title or not apply_url:
                        continue

                    # Strict freshness: real pubDate must be < MAX_JOB_AGE_HOURS
                    is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not is_fresh:
                        continue

                    # Titles are usually "Job Title // Company"
                    if "//" in raw_title:
                        title, company = [s.strip() for s in raw_title.split("//", 1)]
                    else:
                        title, company = raw_title, "Berlin Startup"

                    desc_html = ""
                    content_tag = item.find("encoded") or item.description
                    if content_tag:
                        desc_html = content_tag.get_text()
                    description = self.clean_html(desc_html) or f"{title} at {company}"

                    if not self.is_role_match(title, description, "germany, berlin, tech", target_roles):
                        continue

                    combined_text = f"{title} {description}".lower()
                    is_remote = any(k in combined_text for k in ("remote", "worldwide", "anywhere", "home office"))
                    location = "Berlin, Germany (Remote)" if is_remote else "Berlin, Germany"
                    if not self.is_remote_eligible(location, is_remote, title, description, target_locations):
                        continue

                    results.append({
                        "source": self.name,
                        "external_id": f"bsj_{apply_url.strip('/').split('/')[-1]}",
                        "title": title,
                        "company": company,
                        "location": location,
                        "is_remote": is_remote,
                        "salary": "Competitive / Disclosed in JD",
                        "apply_url": apply_url,
                        "description": description,
                        "tags": "germany, berlin, startups",
                        "posted_at": pub_date,
                        "age_hours": age_hours
                    })
                except Exception:
                    continue
        except Exception as e:
            print(f"[BerlinStartupJobsScraper] Notice: {e}")

        return results
