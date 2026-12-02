import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings

class DailyRemoteScraper(BaseScraper):
    """
    Scraper for DailyRemote (dailyremote.com).
    Fetches fresh remote software and web development jobs.
    """
    def __init__(self):
        super().__init__(name="dailyremote")
        self.urls = [
            "https://dailyremote.com/remote-software-development-jobs",
            "https://dailyremote.com/remote-web-development-jobs"
        ]

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "text/html"}
        results: List[Dict[str, Any]] = []
        seen_urls = set()

        for url in self.urls:
            try:
                resp = requests.get(url, headers=headers, timeout=12)
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                articles = soup.find_all("article")

                for art in articles:
                    h2 = art.find("h2")
                    if not h2:
                        continue

                    title = h2.get_text().strip()
                    a_tag = h2.find("a") or art.find("a", href=lambda h: h and "/remote-job/" in h)
                    if not a_tag or not a_tag.get("href"):
                        continue

                    raw_href = a_tag.get("href")
                    apply_url = f"https://dailyremote.com{raw_href}" if raw_href.startswith("/") else raw_href
                    if apply_url in seen_urls:
                        continue
                    seen_urls.add(apply_url)

                    # Extract company name & meta
                    company = "Unknown"
                    text_parts = [t.strip() for t in art.get_text(separator="\n").split("\n") if t.strip()]
                    if len(text_parts) > 1:
                        # Find non-hidden text
                        for p in text_parts:
                            if p and p != title and "ago" not in p and "·" not in p and len(p) < 40 and "apply" not in p.lower():
                                company = p.replace("Company hidden", "Confidential / Remote Client").strip()
                                break

                    clean_desc = self.clean_html(art.get_text(separator=" "))
                    location = "Worldwide Remote"

                    # Parse date cleanly from short leaf span (not entire article text)
                    date_str = ""
                    for sp in art.find_all("span"):
                        txt = sp.get_text(" ", strip=True)
                        if 0 < len(txt) <= 30 and any(w in txt.lower() for w in ["ago", "today", "yesterday", "min", "hour"]):
                            date_str = txt
                            break
                    is_fresh, age_hours = self.is_posted_under_24h(date_str, max_hours=settings.MAX_JOB_AGE_HOURS)
                    if not is_fresh:
                        continue

                    # Role & Location match
                    if not self.is_role_match(title, clean_desc, "", target_roles):
                        continue
                    if not self.is_location_match(location, target_locations):
                        continue

                    ext_id = f"dr_{apply_url.strip('/').split('/')[-1]}"

                    results.append({
                        "source": self.name,
                        "external_id": ext_id,
                        "title": title,
                        "company": company,
                        "location": location,
                        "is_remote": True,
                        "salary": "Competitive / Disclosed in JD",
                        "apply_url": apply_url,
                        "description": clean_desc,
                        "tags": "software-engineering, frontend, remote",
                        "posted_at": date_str,
                        "age_hours": age_hours
                    })
            except Exception as e:
                print(f"[DailyRemoteScraper] Notice fetching {url}: {e}")

        return results
