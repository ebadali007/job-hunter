from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class RealWorkFromAnywhereScraper(BaseScraper):
    """
    100% FREE Remote Jobs RSS Scraper (RealWorkFromAnywhere.com).
    Uses BeautifulSoup XML/HTML fallback so stray non-XML tokens never crash parsing.
    """

    def __init__(self):
        super().__init__(name="realworkfromanywhere")
        self.feed_url = "https://www.realworkfromanywhere.com/rss.xml"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        resp = self.safe_get(self.feed_url, timeout=12)
        if not resp or resp.status_code != 200:
            return results

        try:
            soup = BeautifulSoup(resp.content, "xml")
            items = soup.find_all("item")
            if not items:
                soup = BeautifulSoup(resp.content, "html.parser")
                items = soup.find_all("item")

            for item in items:
                raw_title = item.title.get_text(strip=True) if item.title else ""
                link_tag = item.find("link")
                apply_url = link_tag.get_text(strip=True) if link_tag and link_tag.get_text(strip=True) else ""
                if not apply_url and link_tag and link_tag.next_sibling:
                    apply_url = str(link_tag.next_sibling).strip()
                pub_date = item.pubDate.get_text(strip=True) if item.pubDate else (item.find("pubdate").get_text(strip=True) if item.find("pubdate") else "")

                if not raw_title or not apply_url:
                    continue

                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                title = raw_title
                company = "Remote Company"
                if " at " in raw_title:
                    title, company = [p.strip() for p in raw_title.rsplit(" at ", 1)]

                raw_desc = item.description.get_text() if item.description else ""
                clean_desc = self.clean_html(raw_desc) or title

                if not self.is_role_match(title, clean_desc, "remote, worldwide", target_roles):
                    continue
                if not self.is_remote_eligible("Worldwide Remote", True, title, clean_desc, target_locations):
                    continue

                results.append({
                    "source": self.name,
                    "external_id": f"rwfa_{apply_url.strip('/').split('/')[-1]}",
                    "title": title,
                    "company": company,
                    "location": "Worldwide Remote",
                    "is_remote": True,
                    "salary": "Competitive / Disclosed in JD",
                    "apply_url": apply_url,
                    "description": clean_desc,
                    "tags": "worldwide, remote, engineering",
                    "posted_at": pub_date,
                    "age_hours": age_hours,
                })
        except Exception as e:
            print(f"[RealWorkFromAnywhereScraper] Notice: {e}")

        return results
