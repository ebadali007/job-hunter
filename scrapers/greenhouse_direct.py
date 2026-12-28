import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings


class GreenhouseDirectScraper(BaseScraper):
    """
    100% FREE Direct Company ATS Scraper (Greenhouse Public API).
    Every link goes directly to the company's official Greenhouse application form
    — zero paywall, zero middleman, zero account required.
    """

    # Curated remote-friendly & global tech companies on Greenhouse
    BOARDS = [
        ("gitlab", "GitLab"),
        ("cloudflare", "Cloudflare"),
        ("vercel", "Vercel"),
        ("netlify", "Netlify"),
        ("datadog", "Datadog"),
        ("figma", "Figma"),
        ("stripe", "Stripe"),
        ("webflow", "Webflow"),
        ("airtable", "Airtable"),
        ("retool", "Retool"),
        ("canonical", "Canonical"),
        ("elastic", "Elastic"),
        ("sentry", "Sentry"),
        ("dropbox", "Dropbox"),
        ("twilio", "Twilio"),
        ("mongodb", "MongoDB"),
        ("postman", "Postman"),
        ("miro", "Miro"),
        ("contentful", "Contentful"),
        ("algolia", "Algolia"),
        ("intercom", "Intercom"),
        ("klaviyo", "Klaviyo"),
        ("okta", "Okta"),
        ("hubspot", "HubSpot"),
        ("automattic", "Automattic"),
        ("launchdarkly", "LaunchDarkly"),
        ("mozilla", "Mozilla"),
        ("wikimedia", "Wikimedia"),
        ("pantheon", "Pantheon"),
        ("ghost", "Ghost"),
        ("brex", "Brex"),
        ("robinhood", "Robinhood"),
        ("coinbase", "Coinbase"),
        ("reddit", "Reddit"),
        ("asana", "Asana"),
        ("gusto", "Gusto"),
        ("duolingo", "Duolingo"),
        ("mercury", "Mercury"),
        ("squarespace", "Squarespace"),
        ("discord", "Discord"),
        ("cockroachlabs", "Cockroach Labs"),
        ("planetscale", "PlanetScale"),
        ("khanacademy", "Khan Academy"),
        ("remote", "Remote"),
    ]

    def __init__(self):
        super().__init__(name="greenhouse_direct")

    def _fetch_board(self, slug: str, company_name: str, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        board_results: List[Dict[str, Any]] = []
        headers = {"User-Agent": USER_AGENTS[0], "Accept": "application/json"}
        try:
            url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
            resp = requests.get(url, headers=headers, timeout=10)
            if resp.status_code != 200:
                return board_results

            for item in resp.json().get("jobs", []):
                title = (item.get("title") or "").strip()
                apply_url = (item.get("absolute_url") or "").strip()
                if not title or not apply_url:
                    continue

                pub_date = item.get("first_published") or item.get("updated_at") or ""
                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                loc_obj = item.get("location") or {}
                location = (loc_obj.get("name") or "Remote").strip()
                clean_desc = self.clean_html(item.get("content") or "")

                is_remote = any(k in location.lower() for k in ("remote", "anywhere", "worldwide", "global"))
                if not self.is_role_match(title, clean_desc, "", target_roles):
                    continue
                if not self.is_remote_eligible(location, is_remote, title, clean_desc, target_locations):
                    continue

                board_results.append({
                    "source": self.name,
                    "external_id": f"gh_{slug}_{item.get('id')}",
                    "title": title,
                    "company": company_name,
                    "location": location,
                    "is_remote": is_remote,
                    "salary": "Competitive / Direct Company Portal",
                    "apply_url": apply_url,
                    "description": clean_desc or f"{title} at {company_name}",
                    "tags": "direct-ats, greenhouse, free-apply",
                    "posted_at": str(pub_date),
                    "age_hours": age_hours,
                })
        except Exception:
            pass
        return board_results

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(self._fetch_board, slug, comp, target_roles, target_locations)
                for slug, comp in self.BOARDS
            ]
            for f in as_completed(futures):
                try:
                    results.extend(f.result())
                except Exception:
                    continue
        return results
