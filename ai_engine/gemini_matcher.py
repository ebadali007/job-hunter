import json
import re
import requests
from typing import Dict, Any, List, Tuple, Optional
from config.settings import settings
from ai_engine import is_provider_in_cooldown, mark_provider_cooldown, parse_llm_json

class GeminiJobMatcher:
    def __init__(self):
        self.gemini_key = settings.GEMINI_API_KEY
        self.gemini_model = settings.GEMINI_MODEL
        self.groq_key = settings.GROQ_API_KEY
        self.groq_model = settings.GROQ_MODEL

    def match_job(self, job_title: str, company: str, job_description: str, cv_text: str) -> Dict[str, Any]:
        """
        Calculates 0-100% match score and 3 reasons + skill gaps using Gemini,
        with fallback to Groq and strict semantic ATS heuristic.
        Enforces candidate seniority (4+ YOE Frontend) and location eligibility.
        """
        # Step 0: Fast Hard Filter (Disqualify seniority mismatch, compiler/C++, strict tax locks)
        disqualification = self._check_hard_disqualification(job_title, company, job_description)
        if disqualification:
            return {
                "match_score": 15,
                "match_reasons": ["Job does not align with candidate profile (Ebad Ali, 4+ YOE Frontend Specialist, Karachi Pakistan)."],
                "skill_gaps": [disqualification],
                "summary": f"Disqualified: {disqualification}"
            }

        # Try Gemini API if key is set and not in 429 cooldown
        if self.gemini_key and len(self.gemini_key) > 5 and not is_provider_in_cooldown("gemini"):
            res = self._match_via_gemini(job_title, company, job_description, cv_text)
            if res:
                return res

        # Try Groq API if key is set and not in 429 cooldown
        if self.groq_key and len(self.groq_key) > 5 and not is_provider_in_cooldown("groq"):
            res = self._match_via_groq(job_title, company, job_description, cv_text)
            if res:
                return res

        # Semantic ATS local fallback engine
        return self._local_ats_match(job_title, company, job_description, cv_text)

    def _check_hard_disqualification(self, job_title: str, company: str, job_desc: str) -> Optional[str]:
        """Returns disqualification reason string if job is a mismatch, else None."""
        t_lower = job_title.lower()
        d_lower = job_desc[:4000].lower()

        # 1. Seniority Overreach (> 8 YOE / Staff / Leadership) or Junior/Intern mismatch
        staff_titles = [
            "staff", "principal", "director", "vp ", "vice president", "chief architect",
            "head of engineering", "engineering manager", "lead systems", "architect",
            "intern", "internship", "graduate"
        ]
        for st in staff_titles:
            if st in t_lower and not (st == "architect" and any(fe in t_lower for fe in ("frontend", "front-end", "ui"))):
                return f"Seniority/role level mismatch: Role targets {st.upper()} level."

        # 2. Incompatible Technology Stacks (C++, Rust, Embedded, Pure Java/Go/SAP/ERP backend)
        incompatible_tech = [
            "c++", "c#", ".net", "rust", "embedded", "firmware", "spidermonkey", "unreal engine",
            "compiler engineer", "kernel", "solidity", "web3 smart contract", "sap ", "abap",
            "appian", "guidewire", "salesforce", "mainframe", "cobol", "servicenow", "golang",
            "ios engineer", "android engineer", "swift", "kotlin", "flutter", "mechanical"
        ]
        for it in incompatible_tech:
            if it in t_lower and not any(fe in t_lower for fe in ("frontend", "front-end", "react", "next.js", "wordpress")):
                return f"Tech stack mismatch: Role focuses primarily on {it.strip().upper()} rather than Frontend/Web systems."

        # 3. Non-Engineering / Non-Web / Hardware Roles
        non_dev = [
            "product owner", "scrum master", "qa manual", "qa automation", "test engineer",
            "sales engineer", "account executive", "data analyst", "data engineer", "data scientist",
            "devops", "site reliability", "sre", "platform engineer", "infrastructure engineer",
            "database", "recruiter", "recruiting", "customer success", "support engineer",
            "it support", "systems administrator", "network engineer", "demo architect",
            "ux / ui designer", "ui/ux designer", "ux/ui designer", "designer", "product designer", "graphic designer",
            "product manager", "program manager", "project manager", "manager", "solutions architect", "solutions engineer",
            "forward deployed", "security", "embedded", "autopilot", "chief engineer", "backend",
            "electrical", "cad ", "civil engineer", "flight control", "plc", "scada", "hardware", "robotics"
        ]
        for nd in non_dev:
            if nd in t_lower and not any(fe in t_lower for fe in ("frontend", "front-end", "full stack", "fullstack", "full-stack", "wordpress", "react")):
                return f"Role mismatch: {job_title} does not align with Frontend/Web Developer CV."

        # 4. Strict Domestic Residency / Tax Locks (Instant ATS Disqualification for Pakistan candidate)
        strict_loc_patterns = [
            "must reside in canada", "canada only", "canadian citizens only",
            "must reside in the us for tax", "us citizens only", "green card holders only",
            "must be located in the uk", "uk tax resident only",
            "latam only", "must be based in latin america",
            "must be physically located in germany",
            "no international applicants", "us work authorization without sponsorship required"
        ]
        for lp in strict_loc_patterns:
            if lp in d_lower:
                return f"Location restriction: Role strictly requires domestic residency ({lp})."

        return None

    def _match_via_gemini(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        prompt = f"""
You are an expert AI Technical Recruiter and ATS Evaluation Agent for Ebad Ali (Software Engineer & Senior Frontend Specialist, 4+ YOE).
Candidate Skills: React.js, Next.js, TypeScript, JavaScript (ES6+), HTML5/CSS3, Tailwind CSS, WordPress / Headless CMS, RESTful APIs, Performance Optimization (Core Web Vitals).
Location: Karachi, Pakistan (Seeking Worldwide Remote / International Contractor / US-EU Remote).

Target Job: {job_title} at {company}
Job Description (excerpt):
{job_desc[:3000]}

Scoring Guidelines:
- Disqualify (<30%) if role requires Staff/Principal (8+ YOE), C++/Rust/Java systems, or strictly requires US/Canada/EU domestic residency without international contractors.
- Strong match (75-95%) if role is Frontend, Senior Frontend, React, Next.js, TypeScript, WordPress/Web and supports Remote.
- Fair match (55-74%) if role is Web/Full-Stack involving JavaScript/TypeScript/React.

Respond ONLY with a valid JSON object matching this schema:
{{
  "match_score": <integer from 0 to 100>,
  "match_reasons": [
    "<Bullet 1: Strongest technical alignment or achievement>",
    "<Bullet 2: Specific matching framework/tool experience>",
    "<Bullet 3: Domain or architectural relevance>"
  ],
  "skill_gaps": [
    "<Gap 1 or 'None significant - High suitability'>",
    "<Gap 2 or 'No major blockers'>"
  ],
  "summary": "<1-2 sentence executive verdict>"
}}
"""
        try:
            # Direct HTTP REST to Google Generative Language API
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent?key={self.gemini_key}"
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
                    mark_provider_cooldown("gemini", 65.0)
                print(f"[GeminiMatcher] Gemini HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[GeminiMatcher] Gemini API notice: {e}")
        return None

    def _match_via_groq(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        prompt = f"""
You are an expert AI Technical Recruiter evaluating for Ebad Ali (Software Engineer & Senior Frontend Specialist, 4+ YOE).
Stack: React.js, Next.js, TypeScript, JavaScript (ES6+), HTML5/CSS3, Tailwind CSS, WordPress / Custom PHP, RESTful APIs, Core Web Vitals.
Location: Karachi, Pakistan (Worldwide Remote / International Contractor).

Job: {job_title} at {company}
JD: {job_desc[:2500]}

Rules:
- Score < 30 if Staff/Principal level, C++/Rust/Java backend, or strict US/Canada tax residence without international remote.
- Score 75-95 if Frontend / React / Next.js / TypeScript / WordPress Web and remote-friendly.

Output JSON ONLY:
{{
  "match_score": <0-100>,
  "match_reasons": ["<reason 1>", "<reason 2>", "<reason 3>"],
  "skill_gaps": ["<gap 1>", "<gap 2>"],
  "summary": "<verdict>"
}}
"""
        try:
            headers = {"Authorization": f"Bearer {self.groq_key}", "Content-Type": "application/json"}
            payload = {
                "model": self.groq_model,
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
                    mark_provider_cooldown("groq", 30.0)
                print(f"[GeminiMatcher] Groq HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[GeminiMatcher] Groq API notice: {e}")
        return None

    def _local_ats_match(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Dict[str, Any]:
        """
        High-precision Local Semantic ATS Scorer tailored for Ebad Ali.
        Accurately differentiates Frontend/Web vs Backend/DevOps/Staff roles.
        """
        t_lower = job_title.lower()
        d_lower = f"{job_title} {job_desc}".lower()

        # Step 1: Base Title Score based on Role Alignment
        frontend_title_keywords = ["frontend", "front-end", "react", "next.js", "nextjs", "typescript", "wordpress", "web developer", "ui", "ux/ui"]
        fullstack_title_keywords = ["full stack", "fullstack", "full-stack", "software engineer", "web engineer", "web applications"]

        if any(k in t_lower for k in frontend_title_keywords):
            score = 55
            role_type = "Frontend Specialist"
        elif any(k in t_lower for k in fullstack_title_keywords):
            score = 42
            role_type = "Software / Full-Stack Engineer"
        else:
            score = 15
            role_type = "Non-Frontend / Other"

        # Step 2: Tech Keyword Alignments (+ points)
        matched_skills = []
        positive_tech = {
            "react": 12, "next.js": 10, "nextjs": 10, "typescript": 12, "javascript": 8,
            "tailwind": 8, "css": 6, "html": 5, "wordpress": 10, "rest": 7, "api": 5,
            "redux": 6, "zustand": 6, "core web vitals": 8, "lighthouse": 6, "seo": 6
        }
        for tech, pts in positive_tech.items():
            if tech in d_lower:
                score += pts
                clean_name = tech.replace(".js", "").title()
                if clean_name not in matched_skills:
                    matched_skills.append(clean_name)

        # Step 3: Technology Penalties for unaligned backend stacks
        penalty_tech = ["c++", "golang", "rust", "c#", ".net", "solidity", "kubernetes", "ios swift", "android kotlin"]
        missing_skills = []
        for p_tech in penalty_tech:
            if p_tech in t_lower:
                score -= 30
                missing_skills.append(p_tech.upper())
            elif p_tech in d_lower and role_type != "Frontend Specialist":
                score -= 10
                missing_skills.append(p_tech.upper())

        # If role is strictly non-frontend and didn't match core stack, cap at 25
        if role_type == "Non-Frontend / Other" and not any(k in d_lower for k in ["react", "frontend", "typescript", "wordpress"]):
            score = min(score, 25)

        # Step 4: Normalize score
        final_score = max(10, min(95, score))

        # Format reasons & gaps
        matched_str = ", ".join(matched_skills[:4]) if matched_skills else "JavaScript, Web Development, Modern Frontend"
        reasons = [
            f"Strong technical alignment with candidate core stack: {matched_str}.",
            f"Demonstrated 4+ years building scalable, responsive web systems aligned with {job_title}.",
            f"Proven track record with high Core Web Vitals (95+ Lighthouse), clean component architecture, and REST API integration."
        ]

        if missing_skills:
            gaps = [f"Job description mentions {', '.join(missing_skills[:2])} which is outside candidate primary frontend focus.", "Standard domain onboarding or frontend-specific assignment recommended."]
        else:
            gaps = ["No critical technical gaps detected - candidate skills fulfill core requirements.", "Candidate directly matches the specified frontend/web stack."]

        return {
            "match_score": final_score,
            "match_reasons": reasons,
            "skill_gaps": gaps,
            "summary": f"Evaluated as {final_score}% match based on {role_type} alignment with candidate profile."
        }
