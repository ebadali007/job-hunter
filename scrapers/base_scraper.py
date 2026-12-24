import re
import html
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, timezone
try:
    from dateutil import parser as date_parser
except ImportError:
    date_parser = None
from bs4 import BeautifulSoup
from config.settings import settings

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
]

class BaseScraper(ABC):
    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        """Fetch jobs and return standardized dictionary list."""
        pass

    def clean_html(self, raw_html: str) -> str:
        """Strip HTML tags, decode entities, and normalize whitespace."""
        if not raw_html:
            return ""
        soup = BeautifulSoup(raw_html, "html.parser")
        for script_or_style in soup(["script", "style", "header", "footer", "nav"]):
            script_or_style.decompose()
        text = soup.get_text(separator=" ")
        text = html.unescape(text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def is_role_match(self, title: str, description: str, tags: str, target_roles: List[str]) -> bool:
        """Check if job matches target frontend/CMS/web engineering roles and excludes mismatches."""
        if not target_roles:
            return True

        title_lower = title.lower()

        # Strict exclusion of non-developer, non-web, unpaid, student, translation, and senior-overreach roles
        EXCLUDED_SUBSTRINGS = [
            "sales", "account executive", "legal", "counsel", "recruiter", "talent acquisition",
            "marketing", "data entry", "office assistant", "copywriter", "content creator",
            "customer support", "customer service", "receptionist", "financial analyst", "accountant",
            "business development", "bdr", "sdr", "sales manager", "commercial lead", "purchasing", "pricing",
            "warehouse", "driver", "nurse", "therapist", "cashier", "clerk",
            "designer", "product manager", "program manager", "project manager", "solutions architect",
            "product owner", "scrum master", "quality assurance", "qa engineer", "test engineer",
            "translator", "translation", "localization", "proofread", "werkstudent", "working student",
            "ehrenamt", "volunteer", "praktikum", "ausbildung", "unpaid", "outsystems", "founding engineer",
            "data analyst", "data engineer", "data scientist", "devops", "site reliability",
            "platform engineer", "infrastructure engineer", "solutions engineer", "support engineer",
            "it support", "systems administrator", "network engineer", "security engineer",
            "embedded", "firmware", "robotics", "hardware", "electrical", "mechanical", "civil engineer",
            "entwickler", "berater", "mitarbeiter", "kundenbetreuung", "schwerpunkt",
            "engineering manager", "head of engineering", "director", "vice president", "chief ",
            "principal", "staff ", "architect", "tech lead", "team lead", "lead engineer", "lead developer",
            "internship", "graduate", "enablement partner", "business partner", "people partner"
        ]
        if any(bad in title_lower for bad in EXCLUDED_SUBSTRINGS):
            return False

        # Word-boundary exclusions (prevent false positives like "internal" or "cloud" or "seniority")
        EXCLUDED_REGEX = re.compile(
            r"\b(intern|senior|sr\.?|lead|l3|l4|iii|iv|qa|sre|vp|c\+\+|c#|rust|golang|solidity|sap|abap|salesforce|ios|android|flutter|react native|mobile)\b",
            re.IGNORECASE,
        )
        if EXCLUDED_REGEX.search(title_lower):
            return False

        # Ensure title reflects software, web, frontend, or CMS engineering (word-boundary to avoid "engineering partner" etc.)
        TECH_TITLE_REGEX = re.compile(
            r"\b(engineer|developer|programmer|frontend|front-end|front end|web|software|react|next\.js|nextjs|wordpress|woocommerce|fullstack|full-stack|full stack|typescript|javascript|coder|cms|php)\b",
            re.IGNORECASE,
        )
        if not TECH_TITLE_REGEX.search(title_lower):
            return False

        combined = f"{title} {tags} {description[:1200]}".lower()
        combined_norm = combined.replace("-", " ").replace("_", " ")

        for role in target_roles:
            role_lower = role.lower()
            role_norm = role_lower.replace("-", " ").replace("_", " ")

            # Direct substring match
            if role_lower in combined or role_norm in combined_norm:
                return True

            # Semantic developer/engineer interchangeable matching
            core_words = [w for w in role_norm.split() if w not in ("developer", "engineer", "dev", "app", "application", "specialist", "mid", "senior", "lead")]
            if core_words and all(w in combined_norm for w in core_words):
                return True

        return False

    def is_location_match(self, location: str, target_locations: List[str]) -> bool:
        """Check if location aligns with target regions or remote status."""
        if not target_locations:
            return True
        loc_lower = (location or "remote").lower()
        if any(w in loc_lower for w in ("remote", "anywhere", "worldwide", "global", "international")):
            return True
        for target in target_locations:
            if target.lower() in loc_lower:
                return True
        return False

    def is_remote_eligible(
        self,
        location: str,
        is_remote: bool,
        title: str = "",
        description: str = "",
        target_locations: Optional[List[str]] = None
    ) -> bool:
        """
        Strict eligibility gate for a Pakistan-based remote candidate:
        - Must be truly remote OR explicitly offer visa sponsorship / relocation.
        - Rejects domestic tax/residency locks (US-only, Canada-only, EU-only, UK-only, LATAM-only).
        - Rejects jobs requiring fluent German or local work permits without sponsorship.
        """
        loc_lower = (location or "").lower()
        title_lower = (title or "").lower()
        desc_lower = (description or "")[:4000].lower()
        combined = f"{loc_lower} {title_lower} {desc_lower}"

        has_visa_reloc = any(
            k in combined
            for k in ("visa sponsorship", "relocation", "sponsor visa", "work visa", "relocate")
        )

        # 1. Reject on-site / hybrid jobs unless visa sponsorship or relocation is explicitly offered
        if not is_remote and not has_visa_reloc:
            return False

        # 2. Reject explicit regional/domestic residency locks in location or title
        loc_title = f"{loc_lower} {title_lower}"
        loc_locks = [
            "us only", "u.s. only", "usa only", "united states only", "remote - us", "remote (us)",
            "us remote", "us-remote", "us based", "us-based", "north america", "americas only",
            "canada only", "uk only", "united kingdom only", "eu only", "europe only",
            "germany only", "latam", "latin america", "brazil", "mexico", "australia only",
            "singapore only", "india only", "philippines only"
        ]
        if any(lock in loc_title for lock in loc_locks) and not has_visa_reloc:
            return False

        # 3. Reject explicit residency / work-auth / no-sponsorship locks in description
        desc_locks = [
            "must reside in the us", "must reside in united states", "must be located in the us",
            "must be located in the united states", "us citizens only", "us citizen", "green card",
            "security clearance", "us work authorization required", "authorized to work in the us",
            "authorized to work in the united states", "must reside in canada", "canadian citizens only",
            "must be located in the uk", "right to work in the uk", "uk tax resident",
            "must be physically located in germany", "eu work permit", "valid work permit for",
            "no visa sponsorship", "unable to sponsor", "cannot sponsor", "will not sponsor",
            "not offering sponsorship", "sponsorship is not available", "no international applicants",
            "latam only", "must be based in latin america", "us & canada only", "us and canada only",
            "north america only", "residents of the united states"
        ]
        if any(lock in desc_lower for lock in desc_locks) and not has_visa_reloc:
            return False

        # 4. Reject roles requiring fluent German
        german_reqs = [
            "fließend deutsch", "sehr gute deutschkenntnisse", "gute deutschkenntnisse",
            "deutschkenntnisse", "verhandlungssicheres deutsch", "fluent german",
            "fluent in german", "german language required", "c1 german", "b2 german"
        ]
        if any(g in combined for g in german_reqs):
            return False

        # 5. If location is a city/country without 'remote' and not visa/relocation, reject
        if not has_visa_reloc and not is_remote and not any(
            w in loc_lower for w in ("remote", "anywhere", "worldwide", "global", "international", "emea", "apac", "pakistan")
        ):
            return False

        if target_locations:
            if has_visa_reloc:
                return True
            return self.is_location_match(location or ("Worldwide Remote" if is_remote else ""), target_locations)
        return True

    def is_posted_under_24h(self, date_val: Any, max_hours: float = 24.0) -> Tuple[bool, float]:
        """
        Calculates job age and verifies if job was posted within max_hours (strictly under 24 hours).
        Returns (is_under_max_hours, age_hours).
        """
        # STRICT FRESHNESS: a job without a verifiable post date is REJECTED
        # (we never assume an unknown-age job is fresh).
        UNKNOWN = (False, 9999.0)
        if date_val is None or str(date_val).strip() == "":
            return UNKNOWN

        now_utc = datetime.now(timezone.utc)

        # Numeric timestamps (epoch seconds / ms), also when passed as digit strings
        if isinstance(date_val, (int, float)) or re.fullmatch(r"\d{9,13}(\.\d+)?", str(date_val).strip()):
            try:
                epoch = float(date_val)
                if epoch > 1e11:  # milliseconds
                    epoch = epoch / 1000.0
                dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
                age_hours = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
                return (age_hours < max_hours, round(age_hours, 1))
            except Exception:
                return UNKNOWN

        date_str = str(date_val).strip()
        lower_str = date_str.lower()

        # Relative date strings ("3 hours ago", "2 days ago", "vor 5 Stunden")
        try:
            if any(k in lower_str for k in ("just now", "moments ago", "just posted", "gerade eben", "new")) and len(lower_str) < 25:
                return True, 0.1

            # Anything measured in weeks / months / years is definitely too old
            if re.search(r"\b\d+\s*(?:w|wk|wks|week|weeks|mo|mos|month|months|y|yr|yrs|year|years|wochen?|monat(?:en)?|jahr(?:en)?)\b", lower_str):
                return False, 9999.0

            min_match = re.search(r"\b(\d+)\s*(?:m|min|mins|minute|minutes|minuten)\b", lower_str)
            if min_match:
                hours = float(min_match.group(1)) / 60.0
                return (hours < max_hours, round(hours, 1))

            hr_match = re.search(r"\b(\d+)\s*(?:h|hr|hrs|hour|hours|stunde|stunden)\b", lower_str)
            if hr_match:
                hours = float(hr_match.group(1))
                return (hours < max_hours, round(hours, 1))

            day_match = re.search(r"\b(\d+)\s*(?:d|day|days|tag|tagen|tage)\b", lower_str)
            if day_match:
                hours = float(day_match.group(1)) * 24.0
                return (hours < max_hours, round(hours, 1))

            if "today" in lower_str or "heute" in lower_str:
                return True, 6.0
            if "yesterday" in lower_str or "gestern" in lower_str:
                return False, 30.0

            # Parse standard ISO / RFC formats with dateutil
            if date_parser:
                dt = date_parser.parse(date_str)
            else:
                dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            else:
                dt = dt.astimezone(timezone.utc)

            age_seconds = (now_utc - dt).total_seconds()
            # If date is slightly in future due to clock skew, clamp to 0
            age_seconds = max(0.0, age_seconds)
            age_hours = age_seconds / 3600.0

            return (age_hours < max_hours, round(age_hours, 1))
        except Exception:
            # STRICT: unparseable date => cannot prove it's fresh => reject
            return UNKNOWN
