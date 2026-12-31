import re
import time
import html
import requests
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
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
]

class BaseScraper(ABC):
    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def fetch_jobs(self, target_roles: List[str], target_locations: List[str]) -> List[Dict[str, Any]]:
        """Fetch jobs and return standardized dictionary list."""
        pass

    def safe_get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 12,
        retries: int = 2,
    ) -> Optional[requests.Response]:
        """Resilient HTTP GET with User-Agent rotation and exponential backoff retries."""
        for attempt in range(retries + 1):
            hdrs = {"User-Agent": USER_AGENTS[attempt % len(USER_AGENTS)]}
            if headers:
                hdrs.update(headers)
            try:
                resp = requests.get(url, params=params, headers=hdrs, timeout=timeout)
                if resp.status_code == 200:
                    return resp
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return resp
            except requests.RequestException:
                if attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return None
        return None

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

    def is_role_match(
        self,
        title: str,
        description: str,
        tags: str,
        target_roles: List[str],
        allow_senior: bool = False,
        min_cv_hits: int = 2,
    ) -> bool:
        """Check if job matches Ebad Ali's Frontend/React/Next/TS/WordPress/CMS skills and excludes mismatches."""
        if not target_roles:
            return True

        title_lower = title.lower()
        has_primary_fe_stack = any(
            k in title_lower
            for k in ("frontend", "front-end", "front end", "react", "next.js", "nextjs", "wordpress", "woocommerce")
        )

        # Strict exclusion of non-developer, non-web, unpaid, student, translation, backend-only, and executive roles
        EXCLUDED_SUBSTRINGS = [
            "sales", "account executive", "legal", "counsel", "recruiter", "talent acquisition",
            "marketing", "data entry", "office assistant", "copywriter", "content creator",
            "customer support", "customer service", "receptionist", "financial analyst", "accountant",
            "business development", "bdr", "sdr", "sales manager", "commercial lead", "purchasing", "pricing",
            "warehouse", "driver", "nurse", "therapist", "cashier", "clerk", "tutor", "teacher", "narrator",
            "designer", "product manager", "program manager", "project manager", "solutions architect",
            "product owner", "scrum master", "quality assurance", "quality engineer", "qa engineer", "test engineer",
            "translator", "translation", "localization", "proofread", "werkstudent", "working student",
            "ehrenamt", "volunteer", "praktikum", "ausbildung", "unpaid", "outsystems", "founding engineer",
            "data analyst", "data engineer", "data scientist", "devops", "site reliability",
            "platform engineer", "infrastructure engineer", "solutions engineer", "support engineer",
            "it support", "systems administrator", "network engineer", "security engineer", "cybersecurity",
            "software engineer in test", "sdet", "machine learning", "applied ai", "ml engineer", "ai model training",
            "backend developer", "backend engineer", "back-end developer", "back-end engineer",
            "embedded", "firmware", "robotics", "hardware", "electrical", "mechanical", "civil engineer",
            "entwickler", "berater", "mitarbeiter", "kundenbetreuung", "schwerpunkt",
            "engineering manager", "head of engineering", "director", "vice president", "chief ",
            "principal", "staff ", "architect", "tech lead", "team lead", "lead engineer", "lead developer",
            "internship", "graduate", "enablement partner", "business partner", "people partner",
            "developer advocate", "devrel", "operations research", "flight dynamics", "functional safety",
            "research engineer", "ai trainer", "ai training", "data annotation", "observability",
            "gpu programming", "sap ", "abap", "salesforce", "dynamics 365", "odoo", "typo3", "drupal", "magento",
            "angular", "django", "ruby on rails", "spring boot"
        ]
        if any(bad in title_lower for bad in EXCLUDED_SUBSTRINGS):
            # Only spare Django/Angular/Odoo if title explicitly highlights React/Next.js/WordPress frontend
            if not (has_primary_fe_stack and any(s in title_lower for s in ("angular", "django"))):
                return False

        # Word-boundary exclusions (prevent false positives like "internal" or "cloud" or "seniority")
        allow_sr = allow_senior or getattr(settings, "ALLOW_SENIOR_ROLES", False)
        senior_pat = "" if allow_sr else "|senior|sr\\.?"
        EXCLUDED_REGEX = re.compile(
            rf"\b(intern|lead|l3|l4|l5|iii|iv|qa|sre|vp|c\+\+|c#|\.net|rust|golang|solidity|sap|abap|salesforce|ios|android|flutter|react native|mobile|python|java|ruby|rails{senior_pat})\b",
            re.IGNORECASE,
        )
        if EXCLUDED_REGEX.search(title_lower):
            if not has_primary_fe_stack:
                return False
            # Even with primary stack in title, block senior/intern/mobile/lead unless allow_sr
            if re.search(rf"\b(intern|lead|l3|l4|l5|iii|iv|vp|react native|ios|android|flutter|mobile{senior_pat})\b", title_lower):
                return False

        # Ensure title reflects software, web, frontend, or CMS engineering
        TECH_TITLE_REGEX = re.compile(
            r"\b(engineer|developer|programmer|frontend|front-end|front end|web|software|react|next\.js|nextjs|wordpress|woocommerce|fullstack|full-stack|full stack|typescript|javascript|coder|cms|php)\b",
            re.IGNORECASE,
        )
        if not TECH_TITLE_REGEX.search(title_lower):
            return False

        combined = f"{title} {tags} {description[:4000]}".lower()
        combined_norm = combined.replace("-", " ").replace("_", " ")

        # Reject senior-heavy YOE requirements (6+ / 7+ / 8+ / 10+ years) when Junior-to-Mid is targeted
        if not allow_sr and re.search(r"\b(?:6|7|8|9|10)\+?\s*(?:years|yrs)\b", combined_norm):
            return False

        for role in target_roles:
            role_lower = role.lower()
            role_norm = role_lower.replace("-", " ").replace("_", " ")

            matched = False
            if role_lower in combined or role_norm in combined_norm:
                matched = True
            else:
                core_words = [w for w in role_norm.split() if w not in ("developer", "engineer", "dev", "app", "application", "specialist", "mid", "senior", "lead")]
                if core_words and all(w in combined_norm for w in core_words):
                    matched = True

            if matched:
                # Require concrete CV frontend/CMS tech signals (never rely on generic "web" or "rest" alone)
                cv_hits = sum(
                    1
                    for k in ("react", "next.js", "nextjs", "typescript", "javascript", "wordpress", "woocommerce", "tailwind", "php", "html5", "css3", "html", "css", "redux", "zustand", "headless cms", "gutenberg", "elementor", "frontend", "front end")
                    if k in combined_norm
                )
                required_hits = 1 if has_primary_fe_stack else min_cv_hits
                if cv_hits < required_hits:
                    return False
                return True

        return False

    @staticmethod
    def is_pakistan_location(location: str, title: str = "", description: str = "") -> bool:
        """True if job explicitly targets Pakistan or Pakistani cities."""
        loc_title = f"{location} {title}".lower()
        pk_markers = ("pakistan", "karachi", "lahore", "islamabad", "rawalpindi", "faisalabad", "multan", "peshawar", "sialkot")
        if any(m in loc_title for m in pk_markers):
            return True
        desc_head = (description or "")[:1500].lower()
        if any(p in desc_head for p in ("remote from pakistan", "based in pakistan", "anywhere in pakistan", "open to pakistan", "hiring in pakistan", "candidates in pakistan", "residents of pakistan")):
            return True
        return False

    def is_location_match(self, location: str, target_locations: List[str]) -> bool:
        """Check if location explicitly supports Worldwide/Global/Remote-Anywhere or Pakistan."""
        if not target_locations:
            return True
        loc_lower = (location or "remote").lower()
        if any(w in loc_lower for w in ("worldwide", "anywhere", "global", "international", "all countries", "pakistan", "karachi", "lahore", "islamabad")):
            return True
        if loc_lower in ("remote", "100% remote", "fully remote", "remote work", "work from home", "telecommute"):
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
        Strict eligibility gate for a Pakistan-based candidate:
        1. Inside Pakistan: MUST explicitly be Remote / WFH / Anywhere in Pakistan (rejects Pakistan on-site only).
        2. Outside Pakistan: MUST accept Pakistani employees (Worldwide / Anywhere / Global / explicitly includes Pakistan / Visa Sponsorship / Relocation).
           Rejects country-locked or regional-resident-locked roles (US, US region, UK, Europe, EU, EMEA-only, India/Mumbai, LATAM, etc.).
        """
        loc_lower = (location or "").lower()
        title_lower = (title or "").lower()
        desc_lower = (description or "")[:4000].lower()
        combined = f"{loc_lower} {title_lower} {desc_lower}"

        has_visa_reloc = any(
            k in combined
            for k in ("visa sponsorship", "relocation", "sponsor visa", "work visa", "relocate")
        )
        is_pk = self.is_pakistan_location(location, title, description)

        # Explicitly reject negative Pakistan statements
        if any(neg in desc_lower for neg in ("excluding pakistan", "not hiring in pakistan", "not open to pakistan", "except pakistan")):
            return False

        # For Pakistan jobs: reject strictly on-site roles unless remote/WFH/telecommute or visa sponsorship
        explicit_onsite = any(o in f"{loc_lower} {title_lower} {desc_lower[:600]}" for o in ("on-site", "onsite", "in-house", "in-office", "office-based"))
        explicit_remote_signal = is_remote or any(
            r in combined for r in ("remote", "work from home", "wfh", "telecommute", "anywhere in pakistan", "worldwide", "anywhere")
        )
        if is_pk:
            if not explicit_remote_signal:
                return False
            if explicit_onsite and "remote" not in loc_lower and "remote" not in title_lower and "anywhere in pakistan" not in combined:
                return False
            return True

        # For Overseas (Non-Pakistan) jobs: MUST be remote or offer visa sponsorship / relocation
        if not explicit_remote_signal and not has_visa_reloc:
            return False

        # Check explicit global markers ("emea" and bare "asia" are NOT assumed open to Pakistan!)
        global_markers = ("worldwide", "anywhere in the world", "anywhere", "global", "all countries", "pakistan", "south asia", "work from anywhere")
        has_global_marker = any(g in loc_lower for g in global_markers)

        # Reject US/UK/EU/EMEA/India/LATAM/APAC country/region-locked jobs unless global/Pakistan/visa marker overrides
        restricted_geos = [
            "us only", "u.s. only", "usa only", "united states", "us region", "u.s. region", "u.s.", "usa",
            "remote - us", "remote (us)", "us remote", "us-remote", "us based", "us-based",
            "north america", "americas", "emea", "eea",
            "canada", "united kingdom", "uk only", "u.k.", "england", "london", "manchester",
            "eu only", "europe", "european union", "germany", "deutschland", "berlin", "munich", "hamburg", "frankfurt",
            "france", "paris", "spain", "madrid", "barcelona", "italy", "netherlands", "amsterdam",
            "poland", "warsaw", "portugal", "lisbon", "ireland", "dublin", "sweden", "norway", "denmark",
            "finland", "switzerland", "zurich", "austria", "vienna", "belgium", "czech", "romania",
            "latam", "latin america", "brazil", "mexico", "argentina", "colombia", "chile",
            "australia", "sydney", "melbourne", "new zealand", "singapore", "india", "bengaluru", "bangalore",
            "gurugram", "mumbai", "dombivli", "delhi", "noida", "pune", "hyderabad", "chennai", "kolkata", "ahmedabad",
            "philippines", "japan", "tokyo", "south korea", "seoul", "vietnam", "indonesia", "malaysia", "thailand",
            "dubai", "uae", "saudi", "riyadh", "israel", "tel aviv",
            "california", "san francisco", "new york", "nyc", "texas", "austin", "seattle", "chicago", "boston", "toronto", "vancouver"
        ]
        loc_title = f"{loc_lower} {title_lower}"
        if not has_global_marker and not has_visa_reloc:
            for geo in restricted_geos:
                if len(geo) <= 4:
                    if re.search(rf"\b{re.escape(geo)}\b", loc_title):
                        return False
                elif geo in loc_title:
                    return False

        # Reject domestic residency, work-auth, or strict foreign timezone locks in description
        hard_residency_locks = [
            "must reside in", "must be located in", "must be based in", "based in europe", "based in the uk",
            "based in the us", "based in india", "eu resident", "eea resident", "only open to residents",
            "residents of the united states", "us citizens only", "us citizen", "green card",
            "security clearance", "us work authorization", "authorized to work in", "eligible to work in the us",
            "work permit for", "work permit required", "canadian citizens only", "uk tax resident",
            "right to work in the uk", "eligible to work in the uk", "eu work permit",
            "no international applicants", "latam only", "us & canada only", "us and canada only",
            "north america only", "us timezone only", "us hours only", "americas only", "europe only",
            "european timezone", "cet timezone only", "w-2 only", "w2 only", "itar ",
            "citizens or permanent residents"
        ]
        global_override = any(
            g in desc_lower for g in ("pakistan", "worldwide remote", "hire globally", "anywhere in the world", "international contractor")
        )
        if not global_override and not has_visa_reloc:
            if any(lock in desc_lower for lock in hard_residency_locks):
                return False
            if not is_remote and any(
                vp in desc_lower for vp in ("no visa sponsorship", "unable to sponsor", "cannot sponsor", "will not sponsor", "not offering sponsorship", "sponsorship is not available")
            ):
                return False

        # Reject roles requiring fluent non-English local languages (German, French, Spanish, Dutch, etc.)
        non_english_reqs = [
            "fließend deutsch", "sehr gute deutschkenntnisse", "gute deutschkenntnisse",
            "deutschkenntnisse", "verhandlungssicheres deutsch", "fluent german",
            "fluent in german", "german language required", "c1 german", "b2 german",
            "fluent in french", "fluent french", "fluent in spanish", "fluent spanish"
        ]
        if any(g in combined for g in non_english_reqs):
            return False

        if target_locations and not has_visa_reloc:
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
