import sys
import json
import argparse
import traceback

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
from datetime import datetime, timezone
import uvicorn
import webbrowser
from config.settings import settings
from database.db import init_db, get_jobs
from scrapers.orchestrator import JobHunterOrchestrator
from email_engine.imap_tracker import IMAPInboxTracker
from email_engine.smtp_digest import EmailDigestSender


def print_banner():
    banner = f"""
========================================================================
       🚀 GLOBAL JOB HUNTER AI AUTOMATION SYSTEM ($0 COST)
========================================================================
  • Candidate:     {settings.CANDIDATE_NAME}
  • Target Roles:  {', '.join(settings.target_roles[:3])}
  • Modalities:    Pakistan Remote + Global Overseas (Accepts Pakistan) | Strict <24h
  • AI Brain:      Google Gemini Multi-Model Cascade / Groq Free API
  • Job Feeds:     Mustakbil PK, Workable, Greenhouse, Ashby, Lever, Himalayas PK/Global, Arbeitnow, Jobicy, RemoteOK, WordPress, NoDesk, RWFA, WorkingNomads, WWR, BerlinStartup, Remotive, HN
  • Dashboard:     http://{settings.HOST}:{settings.PORT}
========================================================================
"""
    print(banner)


def run_smoke_test() -> int:
    """Offline pipeline integrity test (no live scraping or real email send)."""
    init_db()
    from ai_engine.gemini_matcher import GeminiJobMatcher
    from ai_engine.doc_tailor import DocumentTailor

    matcher = GeminiJobMatcher()
    res = matcher._local_ats_match(
        "Frontend Engineer (React / Next.js / TypeScript)",
        "SmokeTest Corp",
        "Looking for React, Next.js, TypeScript, Tailwind CSS, REST APIs, WordPress experience.",
        settings.get_master_cv(),
    )
    assert res["match_score"] >= 60, f"Unexpected low score: {res}"

    tailor = DocumentTailor()
    docs = tailor._local_tailor("Frontend Engineer", "SmokeTest Corp", "React TypeScript Next.js")
    assert docs.get("cover_letter") and docs.get("resume_summary")

    sender = EmailDigestSender()
    msg, _, _ = sender._build_digest_message([], "30 Dec 2026", include_attachments=False)
    assert msg["Subject"]

    print("[SmokeTest] OK: DB, settings, matcher, tailor, and email builder verified.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Global Job Hunter AI Automation System")
    parser.add_argument("--hunt", action="store_true", help="Run one-shot job hunting pipeline directly in CLI")
    parser.add_argument("--continuous", action="store_true", help="Run non-stop continuous autonomous job hunting loop in CLI")
    parser.add_argument("--check-email", action="store_true", help="Check Gmail IMAP for recruiter replies and interview invites")
    parser.add_argument("--digest", action="store_true", help="Dispatch daily email digest with top matched jobs")
    parser.add_argument("--smoke-test", action="store_true", help="Run offline smoke verification of core modules")
    parser.add_argument("--port", type=int, default=settings.PORT, help="Port for the dashboard server")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open dashboard in web browser")

    args = parser.parse_args()

    if args.smoke_test:
        sys.exit(run_smoke_test())

    # Initialize SQLite database
    init_db()
    print_banner()

    if args.continuous:
        import time
        cooldown = settings.CONTINUOUS_COOLDOWN_SECONDS
        print(f"🔄 [CLI Continuous Mode] Non-stop continuous job hunter active! Cooldown between cycles: {cooldown}s")
        orchestrator = JobHunterOrchestrator()
        cycle_count = 1
        while True:
            try:
                print(f"\n=======================================================")
                print(f"🚀 [Continuous Cycle #{cycle_count}] Scanning & Applying...")
                print(f"=======================================================")
                result = orchestrator.run_hunt()
                print(f"✅ [Continuous Cycle #{cycle_count}] Finished: {result}")
                cycle_count += 1
            except KeyboardInterrupt:
                print("\n🛑 [CLI Continuous Mode] Stopped by user.")
                break
            except Exception as e:
                print(f"⚠️ [Continuous Cycle Notice] {e}")
                traceback.print_exc()
            print(f"⏳ Waiting {cooldown}s before next automatic scan...")
            time.sleep(cooldown)
        sys.exit(0)

    if args.hunt:
        print("[CLI Mode] Launching autonomous job hunting cycle...")
        exit_code = 0
        try:
            orchestrator = JobHunterOrchestrator()
            result = orchestrator.run_hunt()
            print(f"\n[CLI Mode] Finished: {result}")
            if (
                settings.ENABLE_EMAIL_DIGEST
                and result.get("tailored", 0) > 0
                and result.get("emailed", 0) == 0
            ):
                cat = result.get("email_error_category") or "email_dispatch_failed"
                reason = result.get("email_error_reason") or "Unknown email transport error"
                print(f"\n[CLI Mode ERROR] Tailored jobs were ready, but email dispatch failed! category={cat} reason={reason}")
                exit_code = 1
        except Exception as e:
            tb = traceback.format_exc()
            print(f"\n[CLI Mode CRASH] Unhandled exception: {e}\n{tb}")
            try:
                health_path = settings.DATA_DIR / "health_status.json"
                with open(health_path, "w", encoding="utf-8") as f:
                    json.dump({
                        "crash": True,
                        "exception": f"{type(e).__name__}: {e}",
                        "crash_traceback": tb,
                        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }, f, indent=2)
            except Exception:
                pass
            exit_code = 1
        sys.exit(exit_code)

    if args.check_email:
        print("[CLI Mode] Checking Gmail inbox for recruiter communications...")
        tracker = IMAPInboxTracker()
        replies = tracker.check_inbox()
        print(f"[CLI Mode] Found {len(replies)} recruiter replies.")
        sys.exit(0)

    if args.digest:
        print("[CLI Mode] Dispatching daily email digest...")
        top_jobs = get_jobs(min_score=settings.MATCH_THRESHOLD, limit=10)
        success = EmailDigestSender().send_daily_digest(top_jobs)
        print(f"[CLI Mode] Digest sent: {success}")
        sys.exit(0)

    # Launch FastAPI Server
    dashboard_url = f"http://{settings.HOST}:{args.port}"
    print(f"✨ Starting Dark-Mode Dashboard UI at: {dashboard_url}")
    print("Press Ctrl+C to stop the system.\n")

    if not args.no_browser:
        try:
            webbrowser.open(dashboard_url)
        except Exception:
            pass

    uvicorn.run(
        "dashboard.app:app",
        host=settings.HOST,
        port=args.port,
        reload=False,
        log_level="info"
    )


if __name__ == "__main__":
    main()
