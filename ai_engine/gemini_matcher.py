import re
import requests
from typing import Dict, Any, Optional
from config.settings import settings
from ai_engine import (
    get_candidate_models,
    is_provider_in_cooldown,
    mark_provider_cooldown,
    parse_llm_json,
)


class GeminiJobMatcher:
    def __init__(self):
        self.gemini_key = settings.GEMINI_API_KEY
        self.gemini_model = settings.GEMINI_MODEL
        self.groq_key = settings.GROQ_API_KEY
        self.groq_model = settings.GROQ_MODEL

    def match_job(
        self,
        job_title: str,
        company: str,
        job_description: str,
        cv_text: str,
        allow_senior: bool = False,
    ) -> Dict[str, Any]:
        """
        Calculates 0-100% match score and 3 reasons + skill gaps using Gemini multi-model cascade,
        with fallback to Groq cascade and calibrated semantic ATS heuristic.
        """
        # Step 0: Fast Hard Filter
        disqualification = self._check_hard_disqualification(
            job_title, company, job_description, allow_senior=allow_senior
        )
        if disqualification:
            return {
                "match_score": 15,
                "match_reasons": ["Job does not align with candidate profile (Ebad Ali, Frontend & CMS Engineer, Karachi Pakistan Remote)."],
                "skill_gaps": [disqualification],
                "summary": f"Disqualified: {disqualification}"
            }

        # Try Gemini API multi-model cascade if key is set
        if self.gemini_key and len(self.gemini_key) > 5 and not is_provider_in_cooldown("gemini"):
            res = self._match_via_gemini(job_title, company, job_description, cv_text)
            if res:
                return res

        # Try Groq API multi-model cascade if key is set
        if self.groq_key and len(self.groq_key) > 5 and not is_provider_in_cooldown("groq"):
            res = self._match_via_groq(job_title, company, job_description, cv_text)
            if res:
                return res

        # Semantic ATS local fallback engine
        return self._local_ats_match(job_title, company, job_description, cv_text)

    def _check_hard_disqualification(
        self,
        job_title: str,
        company: str,
        job_desc: str,
        allow_senior: bool = False,
    ) -> Optional[str]:
        """Returns disqualification reason string if job is a mismatch, else None."""
        t_lower = job_title.lower()
        d_lower = job_desc[:4000].lower()

        # 1. Executive / Staff / Lead / Student / Unpaid mismatch
        level_substrings = [
            "staff ", "principal", "director", "vice president", "chief ",
            "head of engineering", "engineering manager", "lead engineer", "lead developer",
            "tech lead", "team lead", "architect", "internship", "graduate",
            "werkstudent", "working student", "ehrenamt", "volunteer", "praktikum",
            "ausbildung", "unpaid", "founding engineer"
        ]
        for st in level_substrings:
            if st in t_lower:
                return f"Seniority/role level mismatch: Role targets {st.strip().upper()} level."

        senior_pat = "" if allow_senior else "|senior|sr\\.?"
        if re.search(rf"\b(lead|l3|l4|iii|iv|intern{senior_pat})\b", t_lower):
            return "Seniority mismatch: Role targets Senior/Lead/Intern level outside candidate's Junior-to-Mid positioning."

        # 2. Incompatible Technology Stacks
        incompatible_tech = [
            "c++", "c#", ".net", "rust", "embedded", "firmware", "spidermonkey", "unreal engine",
            "compiler engineer", "kernel", "solidity", "web3 smart contract", "sap ", "abap",
            "appian", "guidewire", "salesforce", "mainframe", "cobol", "servicenow", "golang",
            "outsystems", "ios engineer", "android engineer", "swift", "kotlin", "flutter",
            "react native", "mechanical", "angular", "django", "ruby on rails", "typo3", "odoo", "drupal", "magento"
        ]
        for it in incompatible_tech:
            if it in t_lower and not any(fe in t_lower for fe in ("frontend", "front-end", "react ", "next.js", "wordpress")):
                return f"Tech stack mismatch: Role focuses primarily on {it.strip().upper()} rather than Frontend/CMS web systems."

        # 3. Non-Engineering / Non-Web / Translation / QA / Hardware Roles
        non_dev = [
            "product owner", "scrum master", "qa manual", "qa automation", "qa engineer", "test engineer",
            "quality assurance", "tester", "sales engineer", "account executive", "data analyst",
            "data engineer", "data scientist", "devops", "site reliability", "sre",
            "platform engineer", "infrastructure engineer", "database", "recruiter", "recruiting",
            "customer success", "support engineer", "it support", "systems administrator",
            "network engineer", "demo architect", "translator", "translation", "localization",
            "ux / ui designer", "ui/ux designer", "ux/ui designer", "designer", "product designer",
            "graphic designer", "product manager", "program manager", "project manager", "manager",
            "solutions architect", "solutions engineer", "forward deployed", "security", "embedded",
            "autopilot", "chief engineer", "backend", "electrical", "cad ", "civil engineer",
            "flight control", "plc", "scada", "hardware", "robotics", "scientific programmer",
            "enablement partner", "business partner", "people partner", "developer advocate",
            "devrel", "operations research", "flight dynamics", "functional safety",
            "research engineer", "ai trainer", "ai training", "data annotation",
            "quality engineer", "observability", "ai model training", "network automation"
        ]
        for nd in non_dev:
            if nd in t_lower and not any(fe in t_lower for fe in ("frontend", "front-end", "full stack", "fullstack", "full-stack", "wordpress", "react")):
                return f"Role mismatch: {job_title} does not align with Frontend/CMS Developer CV."

        # 4. Strict Domestic Residency / Tax Locks / German Fluency / Non-Pakistan Cities
        strict_loc_patterns = [
            "must reside in canada", "canada only", "canadian citizens only",
            "must reside in the us", "us citizens only", "green card", "us only", "usa only",
            "united states only", "must be located in the us", "authorized to work in the us",
            "us region", "u.s. region", "us hours only", "us timezone only",
            "must be located in the uk", "uk tax resident only", "right to work in the uk", "uk only",
            "latam only", "must be based in latin america", "north america only",
            "must be physically located in germany", "eu only", "europe only", "eu work permit",
            "based in europe", "eu resident", "eea resident",
            "no international applicants", "excluding pakistan", "not hiring in pakistan",
            "fließend deutsch", "deutschkenntnisse", "fluent german", "fluent in german",
            "c1 german", "b2 german"
        ]
        has_visa = any(k in d_lower for k in ("visa sponsorship", "relocation", "sponsor visa"))
        for lp in strict_loc_patterns:
            if lp in d_lower and not (has_visa and "deutsch" not in lp and "german" not in lp):
                return f"Eligibility restriction: Role requires domestic residency/language ({lp})."

        return None

    def _match_via_gemini(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        prompt = f"""
You are an expert AI Technical Recruiter and ATS Evaluation Agent for Ebad Ali (Frontend & CMS Software Engineer, 3+ YOE freelance/agency, BS Software Engineering in progress 2023-2027).
Candidate Skills: React.js, Next.js, TypeScript, JavaScript (ES6+), HTML5/CSS3, Tailwind CSS, WordPress, WooCommerce, Custom PHP Themes, Headless CMS, RESTful APIs, Redux Toolkit, Zustand, Core Web Vitals, Technical SEO.
Location: Karachi, Pakistan (Eligible for Worldwide Remote, Global Async Remote, APAC/EMEA Remote, or roles offering Visa Sponsorship / Relocation).

Target Job: {job_title} at {company}
Job Description (excerpt):
{job_desc[:3000]}

Scoring Guidelines:
- Disqualify (<30%) if role requires Staff/Principal/Director (7+ YOE), C++/Rust/Java/Go/Mobile native, fluent German, or strict US/Canada/UK/EU domestic residency without international contractors or visa sponsorship.
- Strong match (75-95%) if role is Junior-to-Mid Frontend, React, Next.js, TypeScript, WordPress/CMS, or Web Developer and supports Worldwide Remote.
- Fair match (58-74%) if role is Full-Stack JS/TS/PHP web development with frontend overlap.

Respond ONLY with a valid JSON object matching this schema:
{{
  "match_score": <integer from 0 to 100>,
  "match_reasons": [
    "<Bullet 1: Strongest technical alignment>",
    "<Bullet 2: Specific matching framework/CMS experience>",
    "<Bullet 3: Remote/workflow fit>"
  ],
  "skill_gaps": [
    "<Gap 1 or 'None significant - High suitability'>",
    "<Gap 2 or 'No major blockers'>"
  ],
  "summary": "<1-2 sentence executive verdict>"
}}
"""
        for model in get_candidate_models("gemini", self.gemini_model):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.gemini_key}"
                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.2, "response_mime_type": "application/json"}
                }
                resp = requests.post(url, json=payload, timeout=14)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = parse_llm_json(text)
                    if parsed:
                        return {
                            "match_score": int(parsed.get("match_score", 70)),
                            "match_reasons": parsed.get("match_reasons", []),
                            "skill_gaps": parsed.get("skill_gaps", []),
                            "summary": parsed.get("summary", "")
                        }
                else:
                    if resp.status_code == 429:
                        mark_provider_cooldown("gemini", 65.0, model=model)
                    elif resp.status_code in (500, 502, 503, 504):
                        mark_provider_cooldown("gemini", 120.0, model=model)
                    elif resp.status_code in (401, 403):
                        mark_provider_cooldown("gemini", 600.0)
                        print(f"[GeminiMatcher] Gemini auth HTTP {resp.status_code}: {resp.text[:160]}")
                        return None
                    elif resp.status_code in (400, 404):
                        mark_provider_cooldown("gemini", 600.0, model=model)
                    print(f"[GeminiMatcher] Gemini ({model}) HTTP {resp.status_code}: {resp.text[:160]}")
            except Exception as e:
                print(f"[GeminiMatcher] Gemini ({model}) API notice: {e}")
        return None

    def _match_via_groq(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        prompt = f"""
You are an expert AI Technical Recruiter evaluating for Ebad Ali (Frontend & CMS Software Engineer, 3+ YOE freelance/agency, BS SE 2023-2027).
Stack: React.js, Next.js, TypeScript, JavaScript (ES6+), HTML5/CSS3, Tailwind CSS, WordPress, WooCommerce, PHP, RESTful APIs, Core Web Vitals.
Location: Karachi, Pakistan (Worldwide Remote / International Contractor / Visa Relocation).

Job: {job_title} at {company}
JD: {job_desc[:2500]}

Rules:
- Score < 30 if Staff/Principal level, C++/Rust/Java/Go/Mobile native, fluent German required, or strict US/Canada/UK/EU tax residence without international remote/visa.
- Score 75-95 if Junior-to-Mid Frontend / React / Next.js / TypeScript / WordPress Web and worldwide remote-friendly.

Output JSON ONLY:
{{
  "match_score": <0-100>,
  "match_reasons": ["<reason 1>", "<reason 2>", "<reason 3>"],
  "skill_gaps": ["<gap 1>", "<gap 2>"],
  "summary": "<verdict>"
}}
"""
        for model in get_candidate_models("groq", self.groq_model):
            try:
                headers = {"Authorization": f"Bearer {self.groq_key}", "Content-Type": "application/json"}
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"}
                }
                resp = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=12)
                if resp.status_code == 200:
                    data = resp.json()
                    parsed = parse_llm_json(data["choices"][0]["message"]["content"])
                    if parsed:
                        return {
                            "match_score": int(parsed.get("match_score", 70)),
                            "match_reasons": parsed.get("match_reasons", []),
                            "skill_gaps": parsed.get("skill_gaps", []),
                            "summary": parsed.get("summary", "")
                        }
                else:
                    if resp.status_code == 429:
                        mark_provider_cooldown("groq", 35.0, model=model)
                    elif resp.status_code in (500, 502, 503, 504):
                        mark_provider_cooldown("groq", 90.0, model=model)
                    elif resp.status_code in (401, 403):
                        mark_provider_cooldown("groq", 600.0)
                        print(f"[GeminiMatcher] Groq auth HTTP {resp.status_code}: {resp.text[:160]}")
                        return None
                    elif resp.status_code in (400, 404):
                        mark_provider_cooldown("groq", 600.0, model=model)
                    print(f"[GeminiMatcher] Groq ({model}) HTTP {resp.status_code}: {resp.text[:160]}")
            except Exception as e:
                print(f"[GeminiMatcher] Groq ({model}) API notice: {e}")
        return None

    def _local_ats_match(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Dict[str, Any]:
        """
        Calibrated Local Semantic ATS Scorer tailored for Ebad Ali.
        Prevents inflating non-web roles while fairly scoring JS/TS/React/WordPress web engineering matches.
        """
        t_lower = job_title.lower()
        d_lower = f"{job_title} {job_desc}".lower()

        # Step 1: Base Title Score
        frontend_title_keywords = ["frontend", "front-end", "front end", "react", "next.js", "nextjs", "typescript", "wordpress", "woocommerce", "cms", "web developer", "web engineer"]
        fullstack_title_keywords = ["full stack", "fullstack", "full-stack", "software engineer", "software developer", "php developer", "javascript"]

        if any(k in t_lower for k in frontend_title_keywords):
            score = 54
            role_type = "Frontend / CMS Specialist"
        elif any(k in t_lower for k in fullstack_title_keywords):
            score = 44
            role_type = "Software / Full-Stack Engineer"
        else:
            score = 18
            role_type = "Non-Frontend / Other"

        # Step 2: Core Tech Keyword Alignments
        matched_skills = []
        positive_tech = {
            "react": 12, "next.js": 10, "nextjs": 10, "typescript": 12, "javascript": 8,
            "tailwind": 8, "css": 5, "html": 5, "wordpress": 12, "woocommerce": 10,
            "php": 8, "headless cms": 8, "rest": 5, "api": 4, "redux": 6, "zustand": 6,
            "core web vitals": 6, "seo": 5, "git": 4, "frontend": 6
        }
        for tech, pts in positive_tech.items():
            if tech in d_lower:
                score += pts
                clean_name = tech.replace(".js", "").title()
                if clean_name not in matched_skills:
                    matched_skills.append(clean_name)

        # Require at least one core stack match (React, Next.js, TypeScript, WordPress, PHP, JavaScript)
        core_hits = sum(1 for k in ("react", "next.js", "nextjs", "typescript", "wordpress", "woocommerce", "javascript", "php") if k in d_lower)
        if core_hits == 0:
            score = min(score, 40)

        # Step 3: Penalties for unaligned backend/infra/mobile stacks
        penalty_tech = ["c++", "golang", "rust", "c#", ".net", "solidity", "kubernetes", "terraform", "java ", "spring boot", "ruby on rails", "django", "angular", "typo3", "odoo", "ios ", "android ", "flutter", "react native"]
        missing_skills = []
        for p_tech in penalty_tech:
            if p_tech in t_lower:
                score -= 30
                missing_skills.append(p_tech.strip().upper())
            elif p_tech in d_lower and role_type != "Frontend / CMS Specialist":
                score -= 8
                missing_skills.append(p_tech.strip().upper())

        if role_type == "Non-Frontend / Other" and not any(k in d_lower for k in ("react", "frontend", "typescript", "wordpress")):
            score = min(score, 25)

        final_score = max(10, min(95, score))

        matched_str = ", ".join(matched_skills[:4]) if matched_skills else "JavaScript, HTML/CSS, Web Development"
        reasons = [
            f"Technical alignment with candidate stack: {matched_str}.",
            f"3+ years of hands-on freelance and agency experience building responsive web & CMS applications aligned with {job_title}.",
            "Experience delivering reusable UI components, RESTful API integrations, and Core Web Vitals optimization for remote teams."
        ]

        if missing_skills:
            gaps = [
                f"Job description mentions {', '.join(missing_skills[:2])} which is outside candidate's primary frontend/CMS focus.",
                "Verify full-stack/backend expectations before applying."
            ]
        else:
            gaps = [
                "No critical frontend/CMS stack gaps detected.",
                "Candidate matches the core web requirements."
            ]

        return {
            "match_score": final_score,
            "match_reasons": reasons,
            "skill_gaps": gaps,
            "summary": f"Evaluated as {final_score}% match based on {role_type} alignment with candidate profile."
        }
