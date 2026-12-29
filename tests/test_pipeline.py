import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai_engine import get_candidate_models, mark_provider_cooldown, parse_llm_json
from ai_engine.doc_tailor import DocumentTailor
from ai_engine.gemini_matcher import GeminiJobMatcher
from config.settings import settings
from database.sent_history import SentHistory
from email_engine.smtp_digest import EmailDigestSender
from generators.pdf_generator import PDFGenerator
from scrapers.base_scraper import BaseScraper
from scrapers.hn_hiring import HNHiringScraper
from scrapers.orchestrator import JobHunterOrchestrator
from scrapers.realworkfromanywhere import RealWorkFromAnywhereScraper
from scripts import self_heal


class _DummyScraper(BaseScraper):
    def fetch_jobs(self, target_roles, target_locations):
        return []


class TestFiltersAndFreshness(unittest.TestCase):
    def setUp(self):
        self.s = _DummyScraper("dummy")

    def test_freshness_parser(self):
        now = datetime.now(timezone.utc)
        fresh_iso = (now - timedelta(hours=4)).isoformat()
        old_iso = (now - timedelta(hours=48)).isoformat()
        self.assertTrue(self.s.is_posted_under_24h(fresh_iso, 24)[0])
        self.assertFalse(self.s.is_posted_under_24h(old_iso, 24)[0])
        self.assertTrue(self.s.is_posted_under_24h(old_iso, 72)[0])
        self.assertFalse(self.s.is_posted_under_24h("", 24)[0])
        self.assertFalse(self.s.is_posted_under_24h("3 weeks ago", 336)[0])

    def test_role_match_primary_and_senior_fallback(self):
        roles = settings.target_roles
        desc = "We build modern apps using React, Next.js, TypeScript, Tailwind CSS, and REST APIs."
        self.assertTrue(self.s.is_role_match("Frontend Engineer", desc, "", roles, allow_senior=False))
        self.assertTrue(self.s.is_role_match("WordPress Developer", "Custom WordPress & PHP themes", "", roles))
        self.assertFalse(self.s.is_role_match("Senior Frontend Engineer", desc, "", roles, allow_senior=False))
        self.assertTrue(self.s.is_role_match("Senior Frontend Engineer", desc, "", roles, allow_senior=True))
        self.assertFalse(self.s.is_role_match("Staff Security Engineer", desc, "", roles, allow_senior=True))
        self.assertFalse(self.s.is_role_match("AI Trainer - Coding", desc, "", roles, allow_senior=True))

    def test_remote_eligibility_pakistan_and_relocation(self):
        locs = settings.target_locations
        # Worldwide remote even with "no visa sponsorship" clarification must PASS
        self.assertTrue(
            self.s.is_remote_eligible(
                "Worldwide Remote",
                True,
                "Frontend Engineer",
                "100% remote contractor role. Please note we do not offer visa sponsorship.",
                locs,
            )
        )
        # Visa sponsorship / relocation must PASS
        self.assertTrue(
            self.s.is_remote_eligible(
                "Berlin, Germany",
                False,
                "Frontend Engineer",
                "Full visa sponsorship and relocation package to Berlin provided. English speaking.",
                locs,
            )
        )
        # US-only domestic lock must FAIL
        self.assertFalse(
            self.s.is_remote_eligible(
                "Remote - US",
                True,
                "Frontend Engineer",
                "Must reside in the United States.",
                locs,
            )
        )
        # Fluent German lock must FAIL
        self.assertFalse(
            self.s.is_remote_eligible(
                "Worldwide Remote",
                True,
                "Frontend Engineer",
                "Sehr gute Deutschkenntnisse (C1 German) required.",
                locs,
            )
        )


class TestSentHistory(unittest.TestCase):
    def test_zero_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "sent_jobs.json"
            sh = SentHistory(path=hist_path)
            job = {
                "title": "Frontend Developer",
                "company": "Acme Corp",
                "source": "himalayas",
                "external_id": "123",
                "apply_url": "https://acme.com/jobs/123?utm_source=test",
                "match_score": 88,
            }
            self.assertFalse(sh.is_already_sent(job))
            sh.mark_sent([job])

            sh2 = SentHistory(path=hist_path)
            # Same URL without utm_source should still be blocked
            dup = dict(job, apply_url="https://acme.com/jobs/123/", external_id="999")
            self.assertTrue(sh2.is_already_sent(dup))


class TestAIEngineAndPDF(unittest.TestCase):
    def test_parse_llm_json(self):
        raw = "<think>reasoning</think>\n```json\n{\"match_score\": 84, \"match_reasons\": [\"React\"], \"skill_gaps\": []}\n```"
        parsed = parse_llm_json(raw)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["match_score"], 84)

    def test_model_cooldown_failover(self):
        mark_provider_cooldown("gemini", 30.0, model="gemini-3.5-flash-lite")
        models = get_candidate_models("gemini", "gemini-3.5-flash-lite")
        self.assertNotIn("gemini-3.5-flash-lite", models)
        self.assertIn("gemini-2.5-flash-lite", models)

    def test_matcher_and_tailor_local(self):
        matcher = GeminiJobMatcher()
        res = matcher._local_ats_match(
            "React & Next.js Frontend Engineer",
            "TestCo",
            "React, Next.js, TypeScript, Tailwind CSS, REST APIs, WordPress",
            settings.get_master_cv(),
        )
        self.assertGreaterEqual(res["match_score"], 65)

        tailor = DocumentTailor()
        docs = tailor._local_tailor("Frontend Engineer", "TestCo", "React TypeScript")
        self.assertIn("TestCo", docs["cover_letter"])

    def test_reportlab_pdf_and_email_digest_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = PDFGenerator()
            gen.output_dir = Path(tmp)
            cv_path = str(Path(tmp) / "01_Test_CV.pdf")
            cl_path = str(Path(tmp) / "01_Test_CL.pdf")
            gen._build_ats_resume_pdf_reportlab(
                cv_path,
                "TestCo",
                "Frontend Engineer",
                {"resume_summary": "Frontend summary", "tailored_bullets": ["Built React UI"]},
            )
            gen._build_cover_letter_pdf_reportlab(
                cl_path,
                "TestCo",
                "Frontend Engineer",
                "Paragraph one.\n\nParagraph two.",
            )
            self.assertTrue(os.path.exists(cv_path) and os.path.getsize(cv_path) > 500)
            self.assertTrue(os.path.exists(cl_path) and os.path.getsize(cl_path) > 500)

            sender = EmailDigestSender()
            jobs = [{
                "title": "Frontend Engineer",
                "company": "TestCo",
                "location": "Worldwide Remote",
                "salary": "$40k",
                "source": "himalayas",
                "apply_url": "https://example.com/apply",
                "match_score": 88,
                "age_hours": 4.2,
                "match_reasons": json.dumps(["React", "TypeScript"]),
                "tailored_cv_path": cv_path,
                "tailored_cl_path": cl_path,
                "tailored_cover_letter_text": "Hello team.",
            }]
            msg, att_count, total_bytes = sender._build_digest_message(jobs, "30 Dec 2026", include_attachments=True)
            self.assertEqual(att_count, 2)
            self.assertGreater(total_bytes, 1000)
            self.assertIn("Fresh Matching Jobs", msg["Subject"])


class TestScrapersMocked(unittest.TestCase):
    def test_rwfa_malformed_xml_fallback(self):
        now_rfc = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        bad_xml = f"""<?xml version="1.0"?>
        <rss><channel><item>
          <title>Frontend Developer at AcmeRemote</title>
          <link>https://example.com/job/1</link>
          <pubDate>{now_rfc}</pubDate>
          <description>React, Next.js &amp; TypeScript & badtoken remote role.</description>
        </item></channel></rss>""".encode("utf-8")

        mock_resp = MagicMock(status_code=200, content=bad_xml)
        sc = RealWorkFromAnywhereScraper()
        with patch.object(sc, "safe_get", return_value=mock_resp):
            jobs = sc.fetch_jobs(settings.target_roles, settings.target_locations)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "AcmeRemote")

    def test_hn_hiring_scraper(self):
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        story_resp = MagicMock(
            status_code=200,
            json=lambda: {"hits": [{"objectID": "999", "title": "Ask HN: Who is hiring? (Dec 2026)"}]},
        )
        comment_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "hits": [{
                    "objectID": "1001",
                    "parent_id": "999",
                    "created_at": now_iso,
                    "comment_text": "CoolStartup | Frontend Engineer | Worldwide Remote | React, Next.js, TypeScript https://coolstartup.dev/jobs",
                }]
            },
        )
        sc = HNHiringScraper()
        with patch.object(sc, "safe_get", side_effect=[story_resp, comment_resp]):
            jobs = sc.fetch_jobs(settings.target_roles, settings.target_locations)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "CoolStartup")


class TestSelfHealer(unittest.TestCase):
    def test_editable_path_guardrails(self):
        self.assertTrue(self_heal.is_path_editable("scrapers/himalayas.py"))
        self.assertTrue(self_heal.is_path_editable("email_engine/smtp_digest.py"))
        self.assertTrue(self_heal.is_path_editable("config/settings.py"))
        self.assertFalse(self_heal.is_path_editable(".github/workflows/autonomous_hunt.yml"))
        self.assertFalse(self_heal.is_path_editable("scripts/self_heal.py"))
        self.assertFalse(self_heal.is_path_editable("data/sent_jobs.json"))
        self.assertFalse(self_heal.is_path_editable("tests/test_pipeline.py"))
        self.assertFalse(self_heal.is_path_editable(".env"))

    def test_extract_referenced_files(self):
        tb = 'Traceback:\n  File "/home/runner/work/job-hunter/job-hunter/scrapers/jobicy.py", line 42, in fetch_jobs\nKeyError: "jobs"'
        files = self_heal.extract_referenced_files(tb)
        self.assertEqual(files, ["scrapers/jobicy.py"])

    def test_patch_rollback_on_verification_failure(self):
        target = Path(self_heal.BASE_DIR) / "scrapers" / "remotive.py"
        before = target.read_text(encoding="utf-8")
        bad_plan = {
            "diagnosis": "test",
            "patches": [{
                "path": "scrapers/remotive.py",
                "search": "class RemotiveScraper(BaseScraper):",
                "replace": "class RemotiveScraper(BaseScraper): !!!SYNTAX_ERROR",
            }],
        }
        with patch.object(self_heal, "run_verification", return_value=(False, "py_compile failed")):
            ok, patched, _ = self_heal.apply_and_verify_patches(bad_plan)
        after = target.read_text(encoding="utf-8")
        self.assertFalse(ok)
        self.assertEqual(patched, [])
        self.assertEqual(before, after)


class TestOrchestratorDedup(unittest.TestCase):
    def test_evaluate_candidates_prevents_duplicates_across_passes(self):
        orch = JobHunterOrchestrator(log_callback=lambda _: None)
        sel_u, sel_tc, sel_id = set(), set(), set()
        job1 = {
            "source": "himalayas",
            "external_id": "dup-test-1",
            "title": "Frontend Developer",
            "company": "UniqueTestCo",
            "location": "Worldwide Remote",
            "is_remote": True,
            "salary": "$60k",
            "apply_url": "https://example.com/jobs/unique-test-1?utm_source=api",
            "description": "React, Next.js, TypeScript, Tailwind CSS, WordPress, REST APIs",
            "tags": "react, frontend",
            "posted_at": "2026-12-30T00:00:00Z",
            "age_hours": 2.0,
        }
        job1_alt = dict(job1, source="remoteok", external_id="dup-test-2", apply_url="https://remoteok.com/jobs/unique-test-1")

        with patch("scrapers.orchestrator.save_job", return_value=(99999, True)), \
             patch("scrapers.orchestrator.get_job_by_id", return_value=None), \
             patch("scrapers.orchestrator.update_job_match"):
            q1, _ = orch._evaluate_candidates([job1], "React TypeScript", 10, 60, False, sel_u, sel_tc, sel_id)
            q2, _ = orch._evaluate_candidates([job1, job1_alt], "React TypeScript", 10, 52, True, sel_u, sel_tc, sel_id)

        self.assertEqual(len(q1), 1)
        self.assertEqual(len(q2), 0)


if __name__ == "__main__":
    unittest.main()
