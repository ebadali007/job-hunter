from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings

class BerlinStartupJobsScraper(BaseScraper):
    """
    Scraper for Berlin Startup Jobs (berlinstartupjobs.com).
    Focuses on Germany & DACH Startup tech ecosystems.
    Uses headless Playwright Chromium to bypass Cloudflare gracefully.
    """
    def __init__(self):
        super().__init__(name="berlinstartupjobs")
        self.url = "https://berlinstartupjobs.com/engineering/"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []

        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage']
                )
                page = browser.new_page(
                    user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
                )

                page.goto(self.url, wait_until="domcontentloaded", timeout=20000)
                cards = page.query_selector_all("li.bjs-jlid")

                for card in cards:
                    try:
                        title_el = card.query_selector("h4.bjs-jlid__h a")
                        comp_el = card.query_selector("a.bjs-jlid__b")
                        desc_el = card.query_selector("div.bjs-jlid__description")

                        if not title_el:
                            continue

                        title = title_el.inner_text().strip()
                        apply_url = title_el.get_attribute("href")
                        company = comp_el.inner_text().strip() if comp_el else "Berlin Startup"
                        raw_desc = desc_el.inner_text().strip() if desc_el else f"{title} at {company}"

                        if not apply_url:
                            continue

                        # Role match
                        if not self.is_role_match(title, raw_desc, "germany, berlin, tech", target_roles):
                            continue

                        location = "Berlin, Germany (Remote / Hybrid)"
                        ext_id = f"bsj_{apply_url.strip('/').split('/')[-1]}"

                        results.append({
                            "source": self.name,
                            "external_id": ext_id,
                            "title": title,
                            "company": company,
                            "location": location,
                            "is_remote": True,
                            "salary": "Competitive / Disclosed in JD",
                            "apply_url": apply_url,
                            "description": raw_desc,
                            "tags": "germany, berlin, startups, frontend",
                            "posted_at": "Recent",
                            "age_hours": 12.0
                        })
                    except Exception:
                        continue

                browser.close()
        except Exception as e:
            print(f"[BerlinStartupJobsScraper] Notice: {e}")

        return results
