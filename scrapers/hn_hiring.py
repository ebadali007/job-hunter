import re
from typing import List, Dict, Any
from scrapers.base_scraper import BaseScraper
from config.settings import settings


class HNHiringScraper(BaseScraper):
    """
    100% FREE Hacker News 'Ask HN: Who is hiring?' Scraper via Algolia Public API.
    Surfaces direct startup engineering openings (often with direct founder email or ATS URL).
    """

    def __init__(self):
        super().__init__(name="hn_hiring")
        self.story_search = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=3"

    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        resp = self.safe_get(self.story_search, timeout=10)
        if not resp or resp.status_code != 200:
            return results

        try:
            stories = resp.json().get("hits", [])
            hiring_story = next(
                (s for s in stories if "who is hiring" in (s.get("title") or "").lower()),
                None,
            )
            if not hiring_story:
                return results

            story_id = hiring_story.get("objectID")
            comments_url = f"https://hn.algolia.com/api/v1/search_by_date?tags=comment,story_{story_id}&hitsPerPage=100"
            c_resp = self.safe_get(comments_url, timeout=12)
            if not c_resp or c_resp.status_code != 200:
                return results

            for hit in c_resp.json().get("hits", []):
                if str(hit.get("parent_id")) != str(story_id):
                    continue

                created_at = hit.get("created_at") or ""
                is_fresh, age_hours = self.is_posted_under_24h(created_at, max_hours=settings.MAX_JOB_AGE_HOURS)
                if not is_fresh:
                    continue

                raw_html = hit.get("comment_text") or ""
                clean_desc = self.clean_html(raw_html)
                if not clean_desc or len(clean_desc) < 40:
                    continue

                # HN posts typically start with: "Company | Role | Location | REMOTE | ..."
                first_line = clean_desc.split("  ")[0][:220]
                parts = [p.strip() for p in first_line.split("|") if p.strip()]
                company = parts[0][:60] if parts else "HN Startup"
                title = parts[1][:100] if len(parts) > 1 else "Frontend / Full-Stack Engineer"
                location_part = " | ".join(parts[2:4]) if len(parts) > 2 else "Remote"

                is_remote = "remote" in clean_desc[:500].lower() or "anywhere" in clean_desc[:500].lower()
                if not self.is_role_match(title, clean_desc, "startup, remote", target_roles):
                    continue
                if not self.is_remote_eligible(location_part, is_remote, title, clean_desc, target_locations):
                    continue

                url_match = re.search(r"https?://[^\s<>\"']+", clean_desc)
                apply_url = url_match.group(0).rstrip(".,)") if url_match else f"https://news.ycombinator.com/item?id={hit.get('objectID')}"

                results.append({
                    "source": self.name,
                    "external_id": f"hn_{hit.get('objectID')}",
                    "title": title,
                    "company": company,
                    "location": location_part or "Remote",
                    "is_remote": is_remote,
                    "salary": "Disclosed in HN post",
                    "apply_url": apply_url,
                    "description": clean_desc,
                    "tags": "yc, startup, hn-hiring, remote",
                    "posted_at": created_at,
                    "age_hours": age_hours,
                })
        except Exception as e:
            print(f"[HNHiringScraper] Notice: {e}")

        return results
