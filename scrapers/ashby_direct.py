import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper, USER_AGENTS
from config.settings import settings


class AshbyDirectScraper(BaseScraper):
    """
    100% FREE Direct Company ATS Scraper (Ashby Public Posting API).
    Every link goes directly to the company's official jobs.ashbyhq.com application form
    — zero paywall, zero middleman, zero account required.
    """

    BOARDS = [
        ("supabase", "Supabase"),
        ("linear", "Linear"),
        ("posthog", "PostHog"),
        ("zapier", "Zapier"),
        ("kraken.com", "Kraken"),
        ("replit", "Replit"),
        ("vanta", "Vanta"),
        ("ramp", "Ramp"),
        ("notion", "Notion"),
        ("render", "Render"),
        ("clerk", "Clerk"),
        ("resend", "Resend"),
        ("elevenlabs", "ElevenLabs"),
        ("perplexity", "Perplexity"),
        ("stytch", "Stytch"),
        ("modal", "Modal"),
        ("webflow", "Webflow"),
        ("sanity", "Sanity"),
        ("ghost", "Ghost"),
        ("buffer", "Buffer"),
        ("coder", "Coder"),
        ("inngest", "Inngest"),
        ("langchain", "LangChain"),
        ("sentry", "Sentry"),
        ("openrouter", "OpenRouter"),
        ("railway", "Railway"),
        ("llamaindex", "LlamaIndex"),
        ("neon", "Neon"),
        ("n8n", "n8n"),
        ("lovable", "Lovable"),
        ("workos", "WorkOS"),
        ("knock", "Knock"),
        ("vapi", "Vapi"),
        ("qlub", "Qlub"),
        ("triggerdev", "Trigger.dev"),
    ]

    def __init__(self):
        super().__init__(name="ashby_direct")

    def _fetch_board(self, slug: str, company_name: str, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        board_results: List[Dict[str, Any]] = []
        try:
            url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
            resp = self.safe_get(url, headers={"Accept": "application/json"}, timeout=10, retries=1)
            if not resp or resp.status_code != 200:
                return board_results

            for item in resp.json().get("jobs", []):
                title = (item.get("title") or "").strip()
                apply_url = (item.get("applyUrl") or item.get("jobUrl") or "").strip()
                if not title or not apply_url:
                    continue

                pub_date = item.get("publishedAt") or ""
                is_fresh, age_hours = self.is_posted_under_24h(pub_date, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                location = (item.get("location") or "Remote").strip()
                is_remote = bool(item.get("isRemote")) or "remote" in location.lower()
                if is_remote and "remote" not in location.lower():
                    location = f"{location} (Remote)"

                clean_desc = self.clean_html(item.get("descriptionHtml") or item.get("descriptionPlain") or "")

                if not self.is_role_match(title, clean_desc, "", target_roles):
                    continue
                if not self.is_remote_eligible(location, is_remote, title, clean_desc, target_locations):
                    continue

                board_results.append({
                    "source": self.name,
                    "external_id": f"ashby_{slug}_{item.get('id') or apply_url.split('/')[-1]}",
                    "title": title,
                    "company": company_name,
                    "location": location,
                    "is_remote": is_remote,
                    "salary": "Competitive / Direct Company Portal",
                    "apply_url": apply_url,
                    "description": clean_desc or f"{title} at {company_name}",
                    "tags": "direct-ats, ashby, free-apply",
                    "posted_at": str(pub_date),
                    "age_hours": age_hours,
                })
        except Exception:
            pass
        return board_results

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=12) as pool:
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
