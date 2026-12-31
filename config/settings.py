import os
import json
from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Settings(BaseSettings):
    BASE_DIR: Path = BASE_DIR
    DATA_DIR: Path = BASE_DIR / "data"
    APPLICATIONS_DIR: Path = BASE_DIR / "applications"
    DB_PATH: Path = BASE_DIR / "data" / "job_hunter.db"

    # AI Brain (Zero-cost Free Tiers with multi-model self-healing cascade)
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

    # Candidate details
    CANDIDATE_NAME: str = os.getenv("CANDIDATE_NAME", "Ebad Ali")
    CANDIDATE_EMAIL: str = os.getenv("CANDIDATE_EMAIL", "m.ebaadali007@gmail.com")
    CANDIDATE_PHONE: str = os.getenv("CANDIDATE_PHONE", "+92 329 3246454")
    CANDIDATE_LOCATION: str = os.getenv("CANDIDATE_LOCATION", "Karachi, Pakistan (Worldwide Remote)")
    CANDIDATE_LINKEDIN: str = os.getenv("CANDIDATE_LINKEDIN", "https://linkedin.com/in/ebaad-zai-57024b230")
    CANDIDATE_GITHUB: str = os.getenv("CANDIDATE_GITHUB", "https://github.com/ebadali007")
    CANDIDATE_PORTFOLIO: str = os.getenv("CANDIDATE_PORTFOLIO", "https://ebad-ali-portfolio.surge.sh/")

    # Matching & Search Preferences
    MATCH_THRESHOLD: int = int(os.getenv("MATCH_THRESHOLD", "65"))
    ALLOW_SENIOR_ROLES: bool = os.getenv("ALLOW_SENIOR_ROLES", "false").lower() in ("true", "1", "yes")
    TARGET_ROLES_RAW: str = os.getenv(
        "TARGET_ROLES",
        "Frontend Engineer, React Developer, Next.js Developer, TypeScript Developer, JavaScript Developer, WordPress Developer, CMS Engineer, Headless CMS Developer, MERN Stack Developer, Full Stack Developer, UI Developer, Web Developer, Software Engineer"
    )
    TARGET_LOCATIONS_RAW: str = os.getenv(
        "TARGET_LOCATIONS",
        "Worldwide Remote, Remote, Anywhere, Global, International, Pakistan, Karachi, Lahore, Islamabad, Visa Sponsorship, Relocation"
    )
    MIN_SALARY_USD: int = int(os.getenv("MIN_SALARY_USD", "0"))

    # Strict <24h Freshness & Auto-Pilot
    MAX_JOB_AGE_HOURS: int = int(os.getenv("MAX_JOB_AGE_HOURS", "24"))
    AUTO_PILOT_ENABLED: bool = os.getenv("AUTO_PILOT_ENABLED", "true").lower() in ("true", "1", "yes")
    AUTO_PILOT_INTERVAL_MINUTES: int = int(os.getenv("AUTO_PILOT_INTERVAL_MINUTES", "60"))
    CONTINUOUS_HUNT_MODE: bool = os.getenv("CONTINUOUS_HUNT_MODE", "true").lower() in ("true", "1", "yes")
    CONTINUOUS_COOLDOWN_SECONDS: int = int(os.getenv("CONTINUOUS_COOLDOWN_SECONDS", "120"))
    AUTO_APPLY_ENABLED: bool = os.getenv("AUTO_APPLY_ENABLED", "false").lower() in ("true", "1", "yes")
    AUTO_APPLY_MIN_SCORE: int = int(os.getenv("AUTO_APPLY_MIN_SCORE", "65"))
    DAILY_APPLY_TARGET: int = int(os.getenv("DAILY_APPLY_TARGET", "10"))
    DAILY_DIGEST_JOB_COUNT: int = int(os.getenv("DAILY_DIGEST_JOB_COUNT", "10"))

    # Gmail SMTP & IMAP + HTTPS Email / Webhook Fallbacks
    GMAIL_USER: str = os.getenv("GMAIL_USER", "")
    GMAIL_APP_PASSWORD: str = os.getenv("GMAIL_APP_PASSWORD", "")
    NOTIFY_EMAIL: str = os.getenv("NOTIFY_EMAIL", "")
    RESEND_API_KEY: str = os.getenv("RESEND_API_KEY", "")
    RESEND_FROM: str = os.getenv("RESEND_FROM", "Global Job Hunter AI <onboarding@resend.dev>")
    BREVO_API_KEY: str = os.getenv("BREVO_API_KEY", "")
    NTFY_TOPIC: str = os.getenv("NTFY_TOPIC", "")
    DISCORD_WEBHOOK_URL: str = os.getenv("DISCORD_WEBHOOK_URL", "")
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    ENABLE_EMAIL_DIGEST: bool = os.getenv("ENABLE_EMAIL_DIGEST", "false").lower() in ("true", "1", "yes")
    ENABLE_RECRUITER_TRACKER: bool = os.getenv("ENABLE_RECRUITER_TRACKER", "false").lower() in ("true", "1", "yes")
    DAILY_DIGEST_TIME: str = os.getenv("DAILY_DIGEST_TIME", "09:00")

    # Web Dashboard
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "8000"))
    DEBUG: bool = os.getenv("DEBUG", "true").lower() in ("true", "1", "yes")

    @property
    def target_roles(self) -> List[str]:
        return [r.strip() for r in self.TARGET_ROLES_RAW.split(",") if r.strip()]

    @property
    def target_locations(self) -> List[str]:
        return [loc.strip() for loc in self.TARGET_LOCATIONS_RAW.split(",") if loc.strip()]

    def get_profile(self) -> dict:
        profile_path = self.BASE_DIR / "config" / "my_profile.json"
        if profile_path.exists():
            try:
                with open(profile_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "name": self.CANDIDATE_NAME,
            "title": "Frontend & CMS Software Engineer",
            "contact": {
                "email": self.CANDIDATE_EMAIL,
                "phone": self.CANDIDATE_PHONE,
                "location": self.CANDIDATE_LOCATION,
                "linkedin": self.CANDIDATE_LINKEDIN,
                "github": self.CANDIDATE_GITHUB,
                "portfolio": self.CANDIDATE_PORTFOLIO
            }
        }

    def get_master_cv(self) -> str:
        cv_path = self.DATA_DIR / "master_cv.txt"
        if cv_path.exists():
            try:
                with open(cv_path, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception:
                pass
        return f"{self.CANDIDATE_NAME} - Frontend & CMS Software Engineer"


settings = Settings()

# Ensure required directories exist
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.APPLICATIONS_DIR.mkdir(parents=True, exist_ok=True)
