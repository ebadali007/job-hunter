import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings


class WordPressJobsScraper(BaseScraper):
    """
    100% FREE Official WordPress Job Board (jobs.wordpress.net/feed/).
    Zero paywall, direct apply instructions, ideal for WordPress / PHP / WooCommerce / Frontend roles.
    """

    def __init__(self):
        super().__init__(name="wordpress_jobs")
        self.feed_url = "https://jobs.wordpress.net/feed/"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        try:
            resp = self.safe_get(self.feed_url, timeout=12)
            if not resp or resp.status_code != 200:
                return results

            soup = BeautifulSoup(resp.content, "xml")
            for item in soup.find_all("item"):
                title = (item.title.get_text() if item.title else "").strip()
                apply_url = (item.link.get_text() if item.link else "").strip()
                pub_date = (item.pubDate.get_text() if item.pubDate else "").strip()
                raw_desc = item.description.get_text() if item.description else ""
                clean_desc = self.clean_html(raw_desc)

                if not title or not apply_url:
                    continue

                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                combined_wp = f"{title} {clean_desc}".lower()
                explicit_onsite = any(w in combined_wp for w in ("on-site", "onsite", "in-office", "local only", "relocate to"))
                explicit_remote = any(w in combined_wp for w in ("remote", "anywhere", "worldwide", "telecommute", "work from home"))
                is_remote = explicit_remote and not explicit_onsite
                location = "Pakistan (Remote)" if "pakistan" in combined_wp else ("Worldwide Remote" if is_remote else "Location Specified in JD")

                if not self.is_role_match(title, clean_desc, "wordpress, php, frontend, web", target_roles):
                    continue
                if not self.is_remote_eligible(location, is_remote, title, clean_desc, target_locations):
                    continue

                ext_id = f"wpj_{apply_url.strip('/').split('/')[-1]}"
                results.append({
                    "source": self.name,
                    "external_id": ext_id,
                    "title": title,
                    "company": "WordPress Employer",
                    "location": location,
                    "is_remote": is_remote,
                    "salary": "Disclosed in JD",
                    "apply_url": apply_url,
                    "description": clean_desc or title,
                    "tags": "wordpress, php, web, free-apply",
                    "posted_at": pub_date,
                    "age_hours": age_hours,
                })
        except Exception as e:
            print(f"[WordPressJobsScraper] Notice: {e}")

        return results
