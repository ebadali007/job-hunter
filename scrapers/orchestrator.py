import time
import json
import traceback
from typing import List, Dict, Any, Callable, Optional
from config.settings import settings
from database.db import save_job, update_job_match, log_hunting_run, mark_job_status
from scrapers.remotive import RemotiveScraper
from scrapers.remoteok import RemoteOKScraper
from scrapers.weworkremotely import WeWorkRemotelyScraper
from scrapers.jobicy import JobicyScraper
from scrapers.arbeitnow import ArbeitnowScraper
from scrapers.himalayas import HimalayasScraper
from scrapers.dailyremote import DailyRemoteScraper
from scrapers.workingnomads import WorkingNomadsScraper
from scrapers.nodesk import NoDeskScraper
from scrapers.berlinstartupjobs import BerlinStartupJobsScraper
from scrapers.dach_jobs import DachJobsScraper
from scrapers.autonomous_applicant import AutonomousApplicant
from ai_engine.gemini_matcher import GeminiJobMatcher
from ai_engine.doc_tailor import DocumentTailor
from generators.pdf_generator import PDFGenerator
from email_engine.smtp_digest import EmailDigestSender

class JobHunterOrchestrator:
    def __init__(self, log_callback: Optional[Callable[[str], None]] = None):
        self.log_callback = log_callback or (lambda msg: print(f"[Hunter] {msg}"))
        self.scrapers = [
            # Germany & DACH Platforms
            ArbeitnowScraper(),
            BerlinStartupJobsScraper(),
            # DachJobsScraper() disabled: englishjobs.de exposes no post date,
            # so the strict < 24h rule cannot be verified for its jobs.
            # Global & Remote-First Boards
            DailyRemoteScraper(),
            HimalayasScraper(),
            WeWorkRemotelyScraper(),
            WorkingNomadsScraper(),
            NoDeskScraper(),
            RemotiveScraper(),
            RemoteOKScraper(),
            JobicyScraper()
        ]
        self.matcher = GeminiJobMatcher()
        self.tailor = DocumentTailor()
        self.pdf_gen = PDFGenerator()
        self.applicant = AutonomousApplicant(log_callback=self.log, headless=True)

    def log(self, message: str):
        self.log_callback(message)

    def run_hunt(self) -> Dict[str, Any]:
        """
        Autonomous pipeline:
        Scraping (< 24h) -> Deduplication -> AI Scoring -> ATS Document Tailoring -> Autonomous Auto-Apply -> Persistence.
        """
        start_time = time.time()
        self.log("🚀 Initializing Global Autonomous Job Hunter Pipeline...")
        self.log(f"🕒 [Freshness Filter] Enforcing < {settings.MAX_JOB_AGE_HOURS} hours post age (Fresh Jobs Only)")
        self.log(f"🤖 [Auto-Apply] Status: {'ENABLED (Automatic Application)' if settings.AUTO_APPLY_ENABLED else 'MANUAL (One-Click)'}")

        target_roles = settings.target_roles
        target_locations = settings.target_locations
        master_cv = settings.get_master_cv()

        self.log(f"📋 Target Roles: {', '.join(target_roles[:4])}")
        self.log(f"🌍 Target Locations: {', '.join(target_locations[:4])}")
        self.log(f"🎯 Match Threshold: {settings.MATCH_THRESHOLD}%")

        all_scraped: List[Dict[str, Any]] = []
        sources_list = []

        # 1. Multi-source scraping (filtered by < 24h)
        for scraper in self.scrapers:
            try:
                self.log(f"🔎 Scanning fresh (<24h) opportunities from {scraper.name.upper()}...")
                jobs = scraper.fetch_jobs(target_roles, target_locations)
                self.log(f"✅ [{scraper.name.upper()}] Found {len(jobs)} fresh jobs matching criteria.")
                all_scraped.extend(jobs)
                sources_list.append(scraper.name)
            except Exception as e:
                self.log(f"⚠️ Warning scraping {scraper.name}: {e}")

        self.log(f"📦 Total raw fresh opportunities collected: {len(all_scraped)}")

        # 2. Database deduplication, AI Scoring, Tailoring, and Autonomous Auto-Apply
        new_jobs_count = 0
        high_matches_count = 0
        auto_applied_count = 0
        high_match_jobs_list: List[Dict[str, Any]] = []

        # STRICT 24h GATE: drop anything without a verified age or older than the limit
        max_age = settings.MAX_JOB_AGE_HOURS
        fresh_jobs: List[Dict[str, Any]] = []
        for job in all_scraped:
            age = job.get("age_hours")
            try:
                age = float(age)
            except (TypeError, ValueError):
                age = None
            if age is None or age >= max_age:
                continue
            job["posted_epoch"] = time.time() - age * 3600.0
            fresh_jobs.append(job)
        self.log(f"🕒 [Freshness Gate] {len(fresh_jobs)}/{len(all_scraped)} jobs verified posted < {max_age}h ago. Rest dropped.")
        all_scraped = fresh_jobs

        for idx, job in enumerate(all_scraped, start=1):
            try:
                job_id, is_new = save_job(job)
                job["id"] = job_id

                from database.db import get_job_by_id
                existing_row = get_job_by_id(job_id) if not is_new else None
                if existing_row and existing_row.get("status") == "applied":
                    continue

                cv_path = existing_row.get("tailored_cv_path") if existing_row else None
                cl_path = existing_row.get("tailored_cl_path") if existing_row else None
                cl_text = existing_row.get("tailored_cover_letter_text") if existing_row else None
                res_summary = existing_row.get("tailored_resume_summary") if existing_row else None

                if existing_row and existing_row.get("match_score", 0) > 0:
                    score = existing_row["match_score"]
                    reasons = json.loads(existing_row.get("match_reasons", "[]")) if isinstance(existing_row.get("match_reasons"), str) else []
                    gaps = json.loads(existing_row.get("skill_gaps", "[]")) if isinstance(existing_row.get("skill_gaps"), str) else []
                else:
                    new_jobs_count += 1
                    age_info = f" (Posted {job.get('age_hours', 0)}h ago)" if "age_hours" in job else ""
                    self.log(f"⚡ [{new_jobs_count}] Evaluating with AI Brain: {job['title']} @ {job['company']}{age_info}")

                    # 3. AI Skill Matching & Scoring Agent
                    match_result = self.matcher.match_job(
                        job_title=job["title"],
                        company=job["company"],
                        job_description=job["description"],
                        cv_text=master_cv
                    )
                    score = match_result.get("match_score", 0)
                    reasons = match_result.get("match_reasons", [])
                    gaps = match_result.get("skill_gaps", [])

                is_applied = False
                final_app_status = existing_row.get("status") if existing_row else "discovered"

                # 4. Tailoring for High Matches (>= MATCH_THRESHOLD)
                if score >= settings.MATCH_THRESHOLD:
                    high_matches_count += 1
                    if not cv_path:
                        self.log(f"🌟 HIGH MATCH ({score}%): {job['title']} @ {job['company']}! Tailoring ATS Package...")
                        tailored_docs = self.tailor.tailor_documents(
                            job_title=job["title"],
                            company=job["company"],
                            job_description=job["description"],
                            cv_text=master_cv
                        )
                        cl_text = tailored_docs.get("cover_letter")
                        res_summary = tailored_docs.get("resume_summary")
                        cv_path, cl_path = self.pdf_gen.generate_tailored_pdf_package(
                            company=job["company"],
                            job_title=job["title"],
                            tailored_data=tailored_docs
                        )

                    job["tailored_cv_path"] = cv_path
                    job["tailored_cl_path"] = cl_path
                    job["tailored_cover_letter_text"] = cl_text
                    job["tailored_resume_summary"] = res_summary
                    job["match_score"] = score
                    job["match_reasons"] = json.dumps(reasons)
                    high_match_jobs_list.append(job)

                    self.log(f"📄 Tailored ATS Resume & Cover Letter PDF ready for {job['company']}.")

                    # 5. AUTONOMOUS AUTO-APPLY
                    final_app_status = "tailored"
                    if settings.AUTO_APPLY_ENABLED and score >= settings.AUTO_APPLY_MIN_SCORE:
                        self.log(f"🚀 [Auto-Apply Trigger] Automatically submitting application for {job['company']}...")
                        apply_res = self.applicant.apply_job(job)
                        res_status = apply_res.get("status")
                        if res_status == "applied":
                            auto_applied_count += 1
                            is_applied = True
                            final_app_status = "applied"
                            mark_job_status(job_id, "applied")
                        elif res_status in ("prefilled_ready", "email_prepared"):
                            final_app_status = "prefilled_ready"
                            mark_job_status(job_id, "prefilled_ready")
                        elif res_status == "captcha_paused":
                            final_app_status = "captcha_paused"
                            mark_job_status(job_id, "captcha_paused")

                # Update job in database
                update_job_match(
                    job_id=job_id,
                    score=score,
                    reasons=reasons,
                    gaps=gaps,
                    tailored_cv_path=cv_path,
                    tailored_cl_path=cl_path,
                    cover_letter_text=cl_text,
                    resume_summary=res_summary,
                    status=final_app_status if score >= settings.MATCH_THRESHOLD else None
                )

            except Exception as item_err:
                self.log(f"⚠️ Error processing job {job.get('title')}: {item_err}")

        # 6. Backlog Sweep: Apply to any existing database jobs matching the threshold
        if settings.AUTO_APPLY_ENABLED:
            try:
                from database.db import get_jobs
                unapplied_matching = get_jobs(min_score=settings.AUTO_APPLY_MIN_SCORE, limit=20)
                for unapp in unapplied_matching:
                    # Only re-try backlog jobs that are STILL < 24h old
                    posted_epoch = unapp.get("posted_epoch")
                    if posted_epoch and (time.time() - float(posted_epoch)) / 3600.0 >= settings.MAX_JOB_AGE_HOURS:
                        continue
                    if unapp.get("status") != "applied":
                        self.log(f"⚡ [Backlog Auto-Apply] Processing qualified matching job: {unapp['title']} @ {unapp['company']} ({unapp['match_score']}%)")
                        if not unapp.get("tailored_cv_path"):
                            tailored_docs = self.tailor.tailor_documents(
                                job_title=unapp["title"],
                                company=unapp["company"],
                                job_description=unapp["description"],
                                cv_text=master_cv
                            )
                            cv_path, cl_path = self.pdf_gen.generate_tailored_pdf_package(
                                company=unapp["company"],
                                job_title=unapp["title"],
                                tailored_data=tailored_docs
                            )
                            unapp["tailored_cv_path"] = cv_path
                            unapp["tailored_cl_path"] = cl_path
                        
                        apply_res = self.applicant.apply_job(unapp)
                        if apply_res.get("status") == "applied":
                            auto_applied_count += 1
                            mark_job_status(unapp["id"], "applied")
                        elif apply_res.get("status") in ("prefilled_ready", "email_prepared"):
                            mark_job_status(unapp["id"], "prefilled_ready")
                        elif apply_res.get("status") == "captcha_paused":
                            mark_job_status(unapp["id"], "captcha_paused")
                        self.log(f"⚡ [Backlog Auto-Apply] Processing qualified matching job: {unapp['title']} @ {unapp['company']} ({unapp['match_score']}%)")
                        if not unapp.get("tailored_cv_path"):
                            tailored_docs = self.tailor.tailor_documents(
                                job_title=unapp["title"],
                                company=unapp["company"],
                                job_description=unapp["description"],
                                cv_text=master_cv
                            )
                            cv_path, cl_path = self.pdf_gen.generate_tailored_pdf_package(
                                company=unapp["company"],
                                job_title=unapp["title"],
                                tailored_data=tailored_docs
                            )
                            unapp["tailored_cv_path"] = cv_path
                            unapp["tailored_cl_path"] = cl_path
                        
                        apply_res = self.applicant.apply_job(unapp)
                        if apply_res.get("status") == "applied":
                            auto_applied_count += 1
                            mark_job_status(unapp["id"], "applied")
                        elif apply_res.get("status") in ("prefilled_ready", "email_prepared"):
                            mark_job_status(unapp["id"], "prefilled_ready")
                        elif apply_res.get("status") == "captcha_paused":
                            mark_job_status(unapp["id"], "captcha_paused")
            except Exception as back_err:
                self.log(f"⚠️ [Backlog Sweep Notice] {back_err}")

        # 6. Optional Email Digest dispatch
        if settings.ENABLE_EMAIL_DIGEST and high_match_jobs_list:
            self.log(f"📧 Sending Daily Email Digest with {len(high_match_jobs_list)} high-match jobs...")
            EmailDigestSender().send_daily_digest(high_match_jobs_list)

        duration = round(time.time() - start_time, 2)
        summary_log = (
            f"🎉 Autonomous Cycle Finished in {duration}s! Fresh (<24h): {len(all_scraped)} | "
            f"New: {new_jobs_count} | High Matches: {high_matches_count} | Auto-Applied: {auto_applied_count}"
        )
        self.log(summary_log)

        log_hunting_run(
            sources=", ".join(sources_list),
            found=len(all_scraped),
            new_jobs=new_jobs_count,
            high_matches=high_matches_count,
            status="completed",
            logs=summary_log
        )

        return {
            "scraped": len(all_scraped),
            "new": new_jobs_count,
            "high_matches": high_matches_count,
            "auto_applied": auto_applied_count,
            "duration": duration
        }
