import sys
import argparse
import uvicorn
import webbrowser
from config.settings import settings
from database.db import init_db
from scrapers.orchestrator import JobHunterOrchestrator
from email_engine.imap_tracker import IMAPInboxTracker
from email_engine.smtp_digest import EmailDigestSender
from database.db import get_jobs

def print_banner():
    banner = f"""
========================================================================
       🚀 GLOBAL JOB HUNTER AI AUTOMATION SYSTEM ($0 COST)
========================================================================
  • Candidate:     {settings.CANDIDATE_NAME}
  • Target Roles:  {', '.join(settings.target_roles[:3])}
  • Modalities:    Worldwide Remote + US/UK/EU/UAE/AU Relocation
  • AI Brain:      Google Gemini Free Tier / Groq Free API
  • Job Feeds:     Greenhouse Direct, Ashby Direct, Arbeitnow, Himalayas, Remotive, RemoteOK, Jobicy, WordPress Jobs (100% Free)
  • Dashboard:     http://{settings.HOST}:{settings.PORT}
========================================================================
"""
    print(banner)

def main():
    parser = argparse.ArgumentParser(description="Global Job Hunter AI Automation System")
    parser.add_argument("--hunt", action="store_true", help="Run one-shot job hunting pipeline directly in CLI")
    parser.add_argument("--continuous", action="store_true", help="Run non-stop continuous autonomous job hunting loop in CLI")
    parser.add_argument("--check-email", action="store_true", help="Check Gmail IMAP for recruiter replies and interview invites")
    parser.add_argument("--digest", action="store_true", help="Dispatch daily email digest with top matched jobs")
    parser.add_argument("--port", type=int, default=settings.PORT, help="Port for the dashboard server")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open dashboard in web browser")

    args = parser.parse_args()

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
                print("\n[CLI Mode ERROR] Tailored jobs were ready, but email dispatch failed!")
                exit_code = 1
        except Exception as e:
            print(f"\n[CLI Mode Notice] Cycle encountered notice: {e}")
            import traceback
            traceback.print_exc()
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
        top_jobs = get_jobs(min_score=settings.MATCH_THRESHOLD, limit=5)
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
