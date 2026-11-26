import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class DachJobsScraper(BaseScraper):
    """
    Scraper for German and DACH region English tech jobs (EnglishJobs.de & German tech aggregators).
    Targets Germany, Berlin, Munich, Remote DACH tech positions.
    """
    def __init__(self):
        super().__init__(name="dach_jobs")
        self.urls = [
            "https://englishjobs.de/in/berlin",
            "https://englishjobs.de/in/bayern"
        ]

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "text/html"}
        results: List[Dict[str, Any]] = []
        seen = set()

        for url in self.urls:
            try:
                resp = requests.get(url, headers=headers, timeout=12)
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                # Look for clickout links and job cards
                links = soup.find_all("a", href=lambda h: h and "/clickout/" in h)

                for a in links:
                    title = a.get_text().strip()
                    if not title or len(title) < 5 or title in seen:
                        continue
                    seen.add(title)

                    raw_href = a.get("href")
                    apply_url = f"https://englishjobs.de{raw_href}" if raw_href.startswith("/") else raw_href

                    # Parent container often has company & location
                    parent = a.find_parent(["div", "li", "article"])
                    comp_text = "Germany Tech Employer"
                    desc_text = title
                    if parent:
                        desc_text = self.clean_html(parent.get_text(separator=" "))
                        for line in desc_text.split(" "):
                            if len(line) > 3 and line != title and "GmbH" in line or "AG" in line:
                                comp_text = line
                                break

                    # Filter by role
                    if not self.is_role_match(title, desc_text, "germany, dach, english", target_roles):
                        continue

                    location = "Germany / DACH (Open to Remote)"
                    ext_id = f"dach_{hash(apply_url) % 10000000}"

                    results.append({
                        "source": self.name,
                        "external_id": ext_id,
                        "title": title,
                        "company": comp_text,
                        "location": location,
                        "is_remote": True,
                        "salary": "Competitive / Disclosed in JD",
                        "apply_url": apply_url,
                        "description": desc_text or f"English speaking developer role in Germany: {title}",
                        "tags": "germany, dach, english-jobs, software",
                        "posted_at": "Recent",
                        "age_hours": 16.0
                    })
            except Exception as e:
                print(f"[DachJobsScraper] Notice on {url}: {e}")

        return results
