import time
import json
from typing import List, Dict, Any, Callable, Optional
from config.settings import settings
from database.db import save_job, update_job_match, log_hunting_run, mark_job_status, get_job_by_id
from database.sent_history import SentHistory, _normalize_text, _normalize_url
from scrapers.remotive import RemotiveScraper
from scrapers.remoteok import RemoteOKScraper
from scrapers.jobicy import JobicyScraper
from scrapers.arbeitnow import ArbeitnowScraper
from scrapers.himalayas import HimalayasScraper
from scrapers.workingnomads import WorkingNomadsScraper
from scrapers.berlinstartupjobs import BerlinStartupJobsScraper
from scrapers.greenhouse_direct import GreenhouseDirectScraper
from scrapers.ashby_direct import AshbyDirectScraper
from scrapers.lever_direct import LeverDirectScraper
from scrapers.wordpress_jobs import WordPressJobsScraper
from scrapers.weworkremotely import WeWorkRemotelyScraper
from ai_engine.gemini_matcher import GeminiJobMatcher
from ai_engine.doc_tailor import DocumentTailor
from generators.pdf_generator import PDFGenerator
from email_engine.smtp_digest import EmailDigestSender
from scrapers.autonomous_applicant import AutonomousApplicant


class JobHunterOrchestrator:
    def __init__(self, log_callback: Optional[Callable[[str], None]] = None):
        self.log_callback = log_callback or (lambda msg: print(f"[Hunter] {msg}"))
        # 100% FREE-TO-APPLY sources ONLY (Paywalled boards removed: WeWorkRemotely, DailyRemote, NoDesk)
        self.scrapers = [
            # Direct Company ATS Portals (100% Free, Zero Middleman)
            GreenhouseDirectScraper(),
            AshbyDirectScraper(),
            LeverDirectScraper(),
            # Free Remote & Europe/DACH Boards
            ArbeitnowScraper(),
            HimalayasScraper(),
            RemotiveScraper(),
            RemoteOKScraper(),
            JobicyScraper(),
            WorkingNomadsScraper(),
            BerlinStartupJobsScraper(),
            WordPressJobsScraper(),
            WeWorkRemotelyScraper(),
        ]
        self.matcher = GeminiJobMatcher()
        self.tailor = DocumentTailor()
        self.pdf_gen = PDFGenerator()
        self.sent_history = SentHistory()

    def log(self, message: str):
        self.log_callback(message)

    def run_hunt(self) -> Dict[str, Any]:
        """
        Daily Curated 1-Click Pipeline (Option 2):
        1. Scrape fresh jobs posted < 24h ago.
        2. Enforce strict < 24h gate + zero-duplicate filtering (against SentHistory + in-batch).
        3. Score every fresh unseen job strictly against candidate CV & skills.
        4. Select the TOP N (default 10) best matching jobs.
        5. Generate an individual tailored 2-page CV PDF + Cover Letter PDF for EVERY selected job.
        6. Email the daily pack with all individual CVs & Cover Letters attached.
        7. Persist emailed jobs to data/sent_jobs.json so they are NEVER sent again.
        """
        start_time = time.time()
        daily_limit = settings.DAILY_DIGEST_JOB_COUNT
        max_age = settings.MAX_JOB_AGE_HOURS

        # Backup-schedule guard: skip if this slot's batch was already emailed recently
        import os
        skip_hours = float(os.getenv("SKIP_IF_BATCH_RECENT_HOURS", "0") or 0)
        if skip_hours > 0:
            since = self.sent_history.hours_since_last_send()
            if since < skip_hours:
                self.log(f"⏭️ Batch already emailed {since:.1f}h ago (< {skip_hours}h). Backup run skipped.")
                return {"scraped": 0, "new": 0, "high_matches": 0, "emailed": 0, "duration": 0}

        self.log("🚀 Initializing Daily Curated Job Hunter Pipeline (Option 2: Zero-Duplicate Email Pack)...")
        self.log(f"🕒 [Freshness Filter] Strictly < {max_age} hours post age")
        self.log(f"🎯 [Daily Target] Top {daily_limit} NEW matching jobs (Match >= {settings.MATCH_THRESHOLD}%)")
        self.log(f"🛡️ [Duplicate Guard] {len(self.sent_history.data.get('jobs', []))} previously sent jobs blocked from repeating")

        target_roles = settings.target_roles
        target_locations = settings.target_locations
        master_cv = settings.get_master_cv()

        all_scraped: List[Dict[str, Any]] = []
        sources_list: List[str] = []

        # 1. Multi-source scraping (< 24h)
        for scraper in self.scrapers:
            try:
                self.log(f"🔎 Scanning fresh (<{max_age}h) opportunities from {scraper.name.upper()}...")
                jobs = scraper.fetch_jobs(target_roles, target_locations)
                self.log(f"✅ [{scraper.name.upper()}] Found {len(jobs)} fresh jobs.")
                all_scraped.extend(jobs)
                sources_list.append(scraper.name)
            except Exception as e:
                self.log(f"⚠️ Warning scraping {scraper.name}: {e}")

        self.log(f"📦 Total raw opportunities collected: {len(all_scraped)}")

        # 2. Strict < 24h Gate + Zero-Duplicate Filtering (in-batch + SentHistory)
        candidate_jobs: List[Dict[str, Any]] = []
        seen_urls = set()
        seen_tc = set()
        skipped_old = 0
        skipped_dups = 0

        for job in all_scraped:
            age = job.get("age_hours")
            try:
                age = float(age)
            except (TypeError, ValueError):
                age = None
            if age is None or age >= max_age:
                skipped_old += 1
                continue

            # Persistent zero-duplicate check against all previously emailed jobs
            if self.sent_history.is_already_sent(job):
                skipped_dups += 1
                continue

            # In-batch deduplication across scrapers
            u_key = _normalize_url(job.get("apply_url", ""))
            tc_key = f"{_normalize_text(job.get('company', ''))}||{_normalize_text(job.get('title', ''))}"
            if (u_key and u_key in seen_urls) or (tc_key != "||" and tc_key in seen_tc):
                skipped_dups += 1
                continue
            if u_key:
                seen_urls.add(u_key)
            if tc_key != "||":
                seen_tc.add(tc_key)

            job["posted_epoch"] = time.time() - age * 3600.0
            candidate_jobs.append(job)

        self.log(
            f"🕒 [Fresh & Unique Gate] {len(candidate_jobs)} brand-new (<{max_age}h) jobs ready for AI scoring "
            f"(Dropped {skipped_old} old, {skipped_dups} duplicates)."
        )

        # 3. Save & Score all fresh unseen jobs against candidate CV
        qualified_jobs: List[Dict[str, Any]] = []
        new_jobs_count = 0

        for job in candidate_jobs:
            try:
                job_id, is_new = save_job(job)
                job["id"] = job_id

                # Double-check local DB status in case sent earlier locally
                existing = get_job_by_id(job_id) if not is_new else None
                if existing and existing.get("status") in ("emailed", "applied"):
                    continue

                if is_new:
                    new_jobs_count += 1

                age_info = f" (Posted {job.get('age_hours', 0)}h ago)"
                self.log(f"⚡ Evaluating: {job['title']} @ {job['company']}{age_info}")

                match_result = self.matcher.match_job(
                    job_title=job["title"],
                    company=job["company"],
                    job_description=job["description"],
                    cv_text=master_cv,
                )

                score = int(match_result.get("match_score", 0))
                reasons = match_result.get("match_reasons", [])
                gaps = match_result.get("skill_gaps", [])

                job["match_score"] = score
                job["match_reasons"] = json.dumps(reasons)
                job["skill_gaps"] = json.dumps(gaps)

                update_job_match(
                    job_id=job_id,
                    score=score,
                    reasons=reasons,
                    gaps=gaps,
                )

                if score >= settings.MATCH_THRESHOLD:
                    qualified_jobs.append(job)
                    self.log(f"🌟 QUALIFIED ({score}%): {job['title']} @ {job['company']}")
            except Exception as item_err:
                self.log(f"⚠️ Error evaluating {job.get('title')}: {item_err}")

        # 4. Rank qualified jobs (freshest tier first: <24h, 24-72h, 72-168h, 168h+; within tier highest match first) and pick TOP 10
        def _rank_key(job: Dict[str, Any]):
            age = float(job.get("age_hours", 999.0))
            tier = 0 if age < 24.0 else (1 if age < 72.0 else (2 if age < 168.0 else 3))
            return (tier, -int(job.get("match_score", 0)), age)

        qualified_jobs.sort(key=_rank_key)
        selected_jobs = qualified_jobs[:daily_limit]

        under_24h_count = sum(1 for j in selected_jobs if float(j.get("age_hours", 999.0)) < 24.0)
        self.log(
            f"🏆 Selected {len(selected_jobs)} top matching jobs (out of {len(qualified_jobs)} qualified: "
            f"{under_24h_count} posted <24h, {len(selected_jobs) - under_24h_count} from 24-{max_age}h fallback) "
            f"for today's tailored CV & Cover Letter email pack."
        )

        # 5. Generate SEPARATE tailored CV + Cover Letter PDF for EVERY selected job (numbered 01..10)
        tailored_pack: List[Dict[str, Any]] = []
        for idx, job in enumerate(selected_jobs, start=1):
            try:
                prefix = f"{idx:02d}"
                self.log(f"✍️ [{prefix}/{len(selected_jobs):02d}] Tailoring bespoke CV & Cover Letter for {job['title']} @ {job['company']}...")

                tailored_docs = self.tailor.tailor_documents(
                    job_title=job["title"],
                    company=job["company"],
                    job_description=job["description"],
                    cv_text=master_cv,
                )

                cl_text = tailored_docs.get("cover_letter", "")
                res_summary = tailored_docs.get("resume_summary", "")

                cv_path, cl_path = self.pdf_gen.generate_tailored_pdf_package(
                    company=job["company"],
                    job_title=job["title"],
                    tailored_data=tailored_docs,
                    index_prefix=prefix,
                )

                job["tailored_cv_path"] = cv_path
                job["tailored_cl_path"] = cl_path
                job["tailored_cover_letter_text"] = cl_text
                job["tailored_resume_summary"] = res_summary

                update_job_match(
                    job_id=job["id"],
                    score=job["match_score"],
                    reasons=json.loads(job["match_reasons"]) if isinstance(job["match_reasons"], str) else [],
                    gaps=json.loads(job["skill_gaps"]) if isinstance(job["skill_gaps"], str) else [],
                    tailored_cv_path=cv_path,
                    tailored_cl_path=cl_path,
                    cover_letter_text=cl_text,
                    resume_summary=res_summary,
                    status="tailored",
                )

                tailored_pack.append(job)
                self.log(f"📄 [{prefix}] Ready: {cv_path} & {cl_path}")
            except Exception as t_err:
                self.log(f"⚠️ Error tailoring job #{idx} ({job.get('company')}): {t_err}")

        # 6. Autonomous Auto-Apply (when AUTO_APPLY_ENABLED=true)
        applied_count = 0
        if tailored_pack and settings.AUTO_APPLY_ENABLED:
            applicant = AutonomousApplicant(log_callback=self.log, headless=True)
            for job in tailored_pack:
                if applied_count >= settings.DAILY_APPLY_TARGET:
                    break
                if int(job.get("match_score", 0)) < settings.AUTO_APPLY_MIN_SCORE:
                    continue
                try:
                    apply_res = applicant.apply_job(job)
                    if apply_res.get("status") == "applied":
                        applied_count += 1
                        job["auto_applied"] = True
                except Exception as app_err:
                    self.log(f"⚠️ Auto-Apply notice for {job.get('company')}: {app_err}")

        # 7. Email the Daily Pack (with ALL individual CVs & Cover Letters attached) and record sent history
        emailed_count = 0
        if tailored_pack:
            if settings.ENABLE_EMAIL_DIGEST:
                self.log(f"📧 Dispatching Daily Email Pack with {len(tailored_pack)} jobs & {len(tailored_pack)*2} tailored PDFs...")
                sent_ok = EmailDigestSender().send_daily_digest(tailored_pack)
                if sent_ok:
                    emailed_count = len(tailored_pack)
                    self.sent_history.mark_sent(tailored_pack)
                    for job in tailored_pack:
                        if not job.get("auto_applied"):
                            mark_job_status(job["id"], "emailed")
                    self.log(f"✅ Saved {emailed_count} emailed jobs to data/sent_jobs.json (Zero-Duplicate locked).")
                else:
                    self.log("⚠️ Email dispatch did not succeed; sent_jobs.json was NOT updated so jobs won't be lost.")
            else:
                self.log("ℹ️ ENABLE_EMAIL_DIGEST is false; tailored PDFs saved in applications/ without emailing.")
                applied_jobs = [j for j in tailored_pack if j.get("auto_applied")]
                if applied_jobs:
                    self.sent_history.mark_sent(applied_jobs)
        else:
            self.log("ℹ️ No new matching fresh (<24h) jobs found in this run; no email sent.")

        duration = round(time.time() - start_time, 2)
        summary_log = (
            f"🎉 Daily Curated Cycle Finished in {duration}s! Fresh (<{max_age}h) Unique: {len(candidate_jobs)} | "
            f"Qualified: {len(qualified_jobs)} | Tailored & Emailed: {emailed_count} | Auto-Applied: {applied_count}"
        )
        self.log(summary_log)

        log_hunting_run(
            sources=", ".join(sources_list),
            found=len(candidate_jobs),
            new_jobs=new_jobs_count,
            high_matches=len(qualified_jobs),
            status="completed",
            logs=summary_log,
        )

        return {
            "scraped": len(candidate_jobs),
            "new": new_jobs_count,
            "high_matches": len(qualified_jobs),
            "tailored": len(tailored_pack),
            "emailed": emailed_count,
            "auto_applied": applied_count,
            "duration": duration,
        }
