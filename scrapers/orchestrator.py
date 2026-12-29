import os
import time
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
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
from scrapers.nodesk import NoDeskScraper
from scrapers.realworkfromanywhere import RealWorkFromAnywhereScraper
from scrapers.hn_hiring import HNHiringScraper
from ai_engine.gemini_matcher import GeminiJobMatcher
from ai_engine.doc_tailor import DocumentTailor
from generators.pdf_generator import PDFGenerator
from email_engine.smtp_digest import EmailDigestSender
from scrapers.autonomous_applicant import AutonomousApplicant


class JobHunterOrchestrator:
    def __init__(self, log_callback: Optional[Callable[[str], None]] = None):
        self.log_callback = log_callback or (lambda msg: print(f"[Hunter] {msg}"))
        self.scrapers = [
            # Direct Company ATS Portals (100% Free, Zero Middleman)
            GreenhouseDirectScraper(),
            AshbyDirectScraper(),
            LeverDirectScraper(),
            # Free Worldwide Remote & Relocation Boards
            HimalayasScraper(),
            ArbeitnowScraper(),
            JobicyScraper(),
            RemoteOKScraper(),
            WordPressJobsScraper(),
            NoDeskScraper(),
            RealWorkFromAnywhereScraper(),
            WorkingNomadsScraper(),
            WeWorkRemotelyScraper(),
            BerlinStartupJobsScraper(),
            RemotiveScraper(),
            HNHiringScraper(),
        ]
        self.matcher = GeminiJobMatcher()
        self.tailor = DocumentTailor()
        self.pdf_gen = PDFGenerator()
        self.sent_history = SentHistory()

    def log(self, message: str):
        self.log_callback(message)

    @staticmethod
    def _age_tier(age_hours: float) -> int:
        if age_hours < 24.0:
            return 0
        if age_hours < 72.0:
            return 1
        if age_hours < 168.0:
            return 2
        return 3

    def _collect_fresh_candidates(
        self,
        max_age: int,
        target_roles: List[str],
        target_locations: List[str],
        allow_senior: bool = False,
    ):
        prev_allow_sr = settings.ALLOW_SENIOR_ROLES
        prev_max_age = settings.MAX_JOB_AGE_HOURS
        settings.ALLOW_SENIOR_ROLES = allow_senior
        settings.MAX_JOB_AGE_HOURS = max_age

        all_scraped: List[Dict[str, Any]] = []
        sources_list: List[str] = []
        scraper_errors: List[str] = []

        def _run_scraper(scraper):
            return scraper, scraper.fetch_jobs(target_roles, target_locations)

        try:
            self.log(f"🔎 Scanning {len(self.scrapers)} global ATS & remote sources (<{max_age}h) in parallel...")
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = [pool.submit(_run_scraper, sc) for sc in self.scrapers]
                for fut in as_completed(futures):
                    try:
                        sc, jobs = fut.result()
                        self.log(f"✅ [{sc.name.upper()}] Found {len(jobs)} matching jobs.")
                        all_scraped.extend(jobs)
                        sources_list.append(sc.name)
                    except Exception as e:
                        err_txt = f"scraper: {type(e).__name__}: {e}"
                        scraper_errors.append(err_txt)
                        self.log(f"⚠️ Warning scraping source: {e}")
        finally:
            settings.ALLOW_SENIOR_ROLES = prev_allow_sr
            settings.MAX_JOB_AGE_HOURS = prev_max_age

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

            if self.sent_history.is_already_sent(job):
                skipped_dups += 1
                continue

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

        # Evaluate freshest tier (<24h) first, then 24-72h, 72-168h, 168-336h
        candidate_jobs.sort(key=lambda j: (self._age_tier(float(j.get("age_hours", 999.0))), float(j.get("age_hours", 999.0))))
        return candidate_jobs, sources_list, scraper_errors, skipped_old, skipped_dups

    def _evaluate_candidates(
        self,
        candidate_jobs: List[Dict[str, Any]],
        master_cv: str,
        daily_limit: int,
        threshold: int,
        allow_senior: bool = False,
        existing_selected_keys: Optional[set] = None,
        existing_tc_keys: Optional[set] = None,
        existing_job_ids: Optional[set] = None,
    ):
        qualified_jobs: List[Dict[str, Any]] = []
        new_jobs_count = 0
        already_keys = existing_selected_keys if existing_selected_keys is not None else set()
        already_tc = existing_tc_keys if existing_tc_keys is not None else set()
        already_ids = existing_job_ids if existing_job_ids is not None else set()

        for job in candidate_jobs:
            u_key = _normalize_url(job.get("apply_url", ""))
            tc_key = f"{_normalize_text(job.get('company', ''))}||{_normalize_text(job.get('title', ''))}"
            if (u_key and u_key in already_keys) or (tc_key != "||" and tc_key in already_tc):
                continue

            # Once we have filled daily_limit with strictly <24h jobs, stop before scoring older fallback tiers
            tier = self._age_tier(float(job.get("age_hours", 999.0)))
            if tier > 0 and len(qualified_jobs) >= daily_limit:
                break

            try:
                job_id, is_new = save_job(job)
                job["id"] = job_id
                if job_id in already_ids:
                    continue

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
                    allow_senior=allow_senior,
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

                if score >= threshold:
                    qualified_jobs.append(job)
                    if u_key:
                        already_keys.add(u_key)
                    if tc_key != "||":
                        already_tc.add(tc_key)
                    already_ids.add(job_id)
                    self.log(f"🌟 QUALIFIED ({score}%): {job['title']} @ {job['company']}")
            except Exception as item_err:
                self.log(f"⚠️ Error evaluating {job.get('title')}: {item_err}")

        return qualified_jobs, new_jobs_count

    def _write_health_status(self, payload: Dict[str, Any]) -> None:
        try:
            health_path = settings.DATA_DIR / "health_status.json"
            with open(health_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except Exception:
            pass

    def run_hunt(self) -> Dict[str, Any]:
        """
        Daily Curated 1-Click Pipeline with Adaptive Tiered Fallback:
        1. Scan all 15 free global ATS & remote sources (up to MAX_JOB_AGE_HOURS, prioritizing <24h first).
        2. Enforce zero-duplicate guard against SentHistory + DB.
        3. Evaluate <24h jobs first; automatically expand into 24-72h / 3-7d / 7-14d / relaxed fallback if < 10 jobs found.
        4. Generate an individual tailored CV PDF + Cover Letter PDF for EVERY selected job.
        5. Dispatch via Gmail SMTP (with HTTPS Resend/Brevo + Webhook fallbacks) and persist sent_jobs.json.
        """
        start_time = time.time()
        daily_limit = settings.DAILY_DIGEST_JOB_COUNT
        max_age = settings.MAX_JOB_AGE_HOURS
        threshold = settings.MATCH_THRESHOLD

        skip_hours = float(os.getenv("SKIP_IF_BATCH_RECENT_HOURS", "0") or 0)
        if skip_hours > 0:
            since = self.sent_history.hours_since_last_send()
            if since < skip_hours:
                self.log(f"⏭️ Batch already emailed {since:.1f}h ago (< {skip_hours}h). Backup run skipped.")
                return {"scraped": 0, "new": 0, "high_matches": 0, "tailored": 0, "emailed": 0, "auto_applied": 0, "duration": 0}

        self.log("🚀 Initializing Daily Curated Job Hunter Pipeline (Zero-Duplicate + Adaptive Fallback)...")
        self.log(f"🕒 [Freshness Priority] <24h first, fallback window up to {max_age}h")
        self.log(f"🎯 [Daily Target] Top {daily_limit} NEW matching jobs (Match >= {threshold}%)")
        self.log(f"🛡️ [Duplicate Guard] {len(self.sent_history.data.get('jobs', []))} previously sent jobs blocked from repeating")

        target_roles = settings.target_roles
        target_locations = settings.target_locations
        master_cv = settings.get_master_cv()

        # Pass 1: Primary scan (<24h prioritized first, expanding up to MAX_JOB_AGE_HOURS)
        candidate_jobs, sources_list, scraper_errors, skipped_old, skipped_dups = self._collect_fresh_candidates(
            max_age=max_age,
            target_roles=target_roles,
            target_locations=target_locations,
            allow_senior=settings.ALLOW_SENIOR_ROLES,
        )
        self.log(
            f"📦 Total raw/unique unseen candidates: {len(candidate_jobs)} "
            f"(Dropped {skipped_old} old, {skipped_dups} duplicates)."
        )

        selected_keys = set()
        selected_tc_keys = set()
        selected_job_ids = set()
        qualified_jobs, new_jobs_count = self._evaluate_candidates(
            candidate_jobs=candidate_jobs,
            master_cv=master_cv,
            daily_limit=daily_limit,
            threshold=threshold,
            allow_senior=settings.ALLOW_SENIOR_ROLES,
            existing_selected_keys=selected_keys,
            existing_tc_keys=selected_tc_keys,
            existing_job_ids=selected_job_ids,
        )

        # Pass 2 (Self-Healing Adaptive Fallback): if slow day/holiday left < daily_limit jobs,
        # expand window up to 336h and allow compatible senior-titled frontend/CMS roles at >= max(52, threshold - 8)
        if len(qualified_jobs) < daily_limit and not settings.ALLOW_SENIOR_ROLES:
            fallback_age = max(max_age, 336)
            fallback_threshold = max(52, threshold - 8)
            self.log(
                f"🔄 [Adaptive Fallback] Found {len(qualified_jobs)}/{daily_limit} jobs in primary pass; "
                f"expanding up to {fallback_age}h with adaptive match threshold ({fallback_threshold}%)..."
            )
            fb_candidates, _, fb_errors, _, _ = self._collect_fresh_candidates(
                max_age=fallback_age,
                target_roles=target_roles,
                target_locations=target_locations,
                allow_senior=True,
            )
            scraper_errors.extend(fb_errors)
            fb_qualified, fb_new = self._evaluate_candidates(
                candidate_jobs=fb_candidates,
                master_cv=master_cv,
                daily_limit=daily_limit - len(qualified_jobs),
                threshold=fallback_threshold,
                allow_senior=True,
                existing_selected_keys=selected_keys,
                existing_tc_keys=selected_tc_keys,
                existing_job_ids=selected_job_ids,
            )
            qualified_jobs.extend(fb_qualified)
            new_jobs_count += fb_new

        # Rank qualified jobs: freshest tier first (<24h, 24-72h, 72-168h, 168h+), then highest match score
        def _rank_key(job: Dict[str, Any]):
            age = float(job.get("age_hours", 999.0))
            return (self._age_tier(age), -int(job.get("match_score", 0)), age)

        qualified_jobs.sort(key=_rank_key)
        selected_jobs = qualified_jobs[:daily_limit]

        under_24h_count = sum(1 for j in selected_jobs if float(j.get("age_hours", 999.0)) < 24.0)
        self.log(
            f"🏆 Selected {len(selected_jobs)} top matching jobs (out of {len(qualified_jobs)} qualified: "
            f"{under_24h_count} posted <24h, {len(selected_jobs) - under_24h_count} from adaptive fallback) "
            f"for today's tailored CV & Cover Letter email pack."
        )

        # Generate SEPARATE tailored CV + Cover Letter PDF for EVERY selected job (numbered 01..10)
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

        # Autonomous Auto-Apply (when AUTO_APPLY_ENABLED=true)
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

        # Dispatch email & record sent history
        emailed_count = 0
        email_error_category = ""
        email_error_reason = ""
        if tailored_pack:
            sender = EmailDigestSender()
            if settings.ENABLE_EMAIL_DIGEST:
                self.log(f"📧 Dispatching Daily Email Pack with {len(tailored_pack)} jobs & {len(tailored_pack)*2} tailored PDFs...")
                sent_ok = sender.send_daily_digest(tailored_pack)
                if sent_ok:
                    emailed_count = len(tailored_pack)
                    self.sent_history.mark_sent(tailored_pack)
                    for job in tailored_pack:
                        if not job.get("auto_applied"):
                            mark_job_status(job["id"], "emailed")
                    self.log(f"✅ Saved {emailed_count} emailed jobs to data/sent_jobs.json (Zero-Duplicate locked).")
                else:
                    email_error_category = sender.last_error_category or "email_dispatch_failed"
                    email_error_reason = sender.last_error_reason
                    self.log("⚠️ Email dispatch did not succeed; sent_jobs.json was NOT updated so jobs won't be lost.")
            else:
                self.log("ℹ️ ENABLE_EMAIL_DIGEST is false; tailored PDFs saved in applications/ without emailing.")
                sender.write_markdown_digest(tailored_pack, datetime.now().strftime("%d %b %Y"))
                applied_jobs = [j for j in tailored_pack if j.get("auto_applied")]
                if applied_jobs:
                    self.sent_history.mark_sent(applied_jobs)
        else:
            self.log("ℹ️ No new matching unseen jobs found in this run; no email sent.")

        duration = round(time.time() - start_time, 2)
        summary_log = (
            f"🎉 Daily Curated Cycle Finished in {duration}s! Unseen Candidates: {len(candidate_jobs)} | "
            f"Qualified: {len(qualified_jobs)} | Tailored: {len(tailored_pack)} | Emailed: {emailed_count} | Auto-Applied: {applied_count}"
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

        result = {
            "scraped": len(candidate_jobs),
            "new": new_jobs_count,
            "high_matches": len(qualified_jobs),
            "tailored": len(tailored_pack),
            "emailed": emailed_count,
            "auto_applied": applied_count,
            "duration": duration,
            "email_error_category": email_error_category,
            "email_error_reason": email_error_reason,
            "scraper_errors": scraper_errors,
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self._write_health_status(result)
        return result
