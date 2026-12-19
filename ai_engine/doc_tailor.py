import json
import requests
from typing import Dict, Any, Optional
from config.settings import settings
from ai_engine import is_provider_in_cooldown, mark_provider_cooldown, parse_llm_json

class DocumentTailor:
    def __init__(self):
        self.gemini_key = settings.GEMINI_API_KEY
        self.gemini_model = settings.GEMINI_MODEL
        self.groq_key = settings.GROQ_API_KEY
        self.groq_model = settings.GROQ_MODEL

    def tailor_documents(
        self,
        job_title: str,
        company: str,
        job_description: str,
        cv_text: str
    ) -> Dict[str, Any]:
        """
        Generates tailored ATS resume summary, customized bullet points,
        and personalized cover letter.
        """
        if self.gemini_key and len(self.gemini_key) > 5 and not is_provider_in_cooldown("gemini"):
            res = self._tailor_via_gemini(job_title, company, job_description, cv_text)
            if res:
                return res

        if self.groq_key and len(self.groq_key) > 5 and not is_provider_in_cooldown("groq"):
            res = self._tailor_via_groq(job_title, company, job_description, cv_text)
            if res:
                return res

        return self._local_tailor(job_title, company, job_description)

    def _tailor_via_gemini(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        profile = settings.get_profile()
        name = profile.get("name", settings.CANDIDATE_NAME)

        prompt = f"""
You are an expert Executive Career Coach and ATS Optimization Specialist.
Tailor an ATS-optimized Resume Summary and a bespoke Cover Letter for the following application.

Applicant: {name}
Target Role: {job_title}
Target Company: {company}

Job Description Excerpt:
{job_desc[:2500]}

Applicant CV Details:
{cv_text[:3000]}

Respond with valid JSON ONLY:
{{
  "resume_summary": "<3-4 sentences highly tailored ATS summary emphasizing matching skills>",
  "tailored_bullets": [
    "<Achievement bullet tailored with metrics and matching technologies>",
    "<Achievement bullet 2>",
    "<Achievement bullet 3>",
    "<Achievement bullet 4>"
  ],
  "cover_letter": "<Full tailored cover letter addressed to Hiring Team at {company}, 3-4 professional paragraphs highlighting exact relevance, enthusiasm, and achievements. End with formal sign-off from {name}>"
}}
"""
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent?key={self.gemini_key}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.3, "response_mime_type": "application/json"}
            }
            resp = requests.post(url, json=payload, timeout=18)
            if resp.status_code == 200:
                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = parse_llm_json(text)
                if parsed:
                    return parsed
            else:
                if resp.status_code == 429:
                    mark_provider_cooldown("gemini", 65.0)
                print(f"[DocumentTailor] Gemini HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[DocumentTailor] Gemini tailoring notice: {e}")
        return None

    def _tailor_via_groq(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        profile = settings.get_profile()
        name = profile.get("name", settings.CANDIDATE_NAME)

        prompt = f"""
Tailor an ATS Resume Summary and Cover Letter for:
Applicant: {name}
Job: {job_title} at {company}
JD: {job_desc[:2000]}
CV: {cv_text[:2500]}

Output JSON ONLY with keys "resume_summary", "tailored_bullets" (array), "cover_letter".
"""
        try:
            headers = {"Authorization": f"Bearer {self.groq_key}", "Content-Type": "application/json"}
            payload = {
                "model": self.groq_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
                "response_format": {"type": "json_object"}
            }
            resp = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=14)
            if resp.status_code == 200:
                data = resp.json()
                parsed = parse_llm_json(data["choices"][0]["message"]["content"])
                if parsed:
                    return parsed
            else:
                if resp.status_code == 429:
                    mark_provider_cooldown("groq", 30.0)
                print(f"[DocumentTailor] Groq HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[DocumentTailor] Groq tailoring notice: {e}")
        return None

    def _local_tailor(self, job_title: str, company: str, job_desc: str) -> Dict[str, Any]:
        profile = settings.get_profile()
        name = profile.get("name", settings.CANDIDATE_NAME)
        contact = profile.get("contact", {})
        email = contact.get("email", settings.CANDIDATE_EMAIL)
        phone = contact.get("phone", settings.CANDIDATE_PHONE)
        linkedin = contact.get("linkedin", settings.CANDIDATE_LINKEDIN)

        summary = (
            f"Software Engineer &amp; CMS Engineer with 4+ years of practical experience building responsive web applications, "
            f"custom WordPress/WooCommerce platforms, and modern frontend interfaces tailored for <strong>{job_title}</strong> at <strong>{company}</strong>. "
            f"Skilled in React.js, Next.js, TypeScript, Tailwind CSS, PHP, and REST APIs, and experienced using AI tools "
            f"(Claude AI, Antigravity, Cursor, Kiro, and ChatGPT) to deliver clean, maintainable work reliably."
        )

        bullets = [
            f"Build and maintain responsive web applications and UI components using React.js, Next.js, TypeScript, and Tailwind CSS aligned with {company}'s stack.",
            "Develop custom WordPress themes, WooCommerce storefronts, and Headless CMS setups integrated with third-party REST APIs.",
            "Use AI engineering tools (Claude AI, Antigravity, Cursor, Kiro, ChatGPT) to speed up prototyping, debugging, and clean code delivery."
        ]

        cover_letter = f"""Dear Hiring Team at {company},

I am writing to express my interest in the {job_title} position at {company}. As a Software Engineer and CMS Engineer with over 4 years of hands-on experience in React.js, Next.js, TypeScript, Tailwind CSS, WordPress, and PHP, I enjoy building fast, reliable, and easy-to-maintain web products.

In my recent work, I have built responsive web applications, custom WordPress and WooCommerce platforms, and clean REST API integrations for remote teams and clients. I also actively work with modern AI development tools — including Claude AI, Antigravity, Cursor, Kiro, and ChatGPT — to prototype, debug, and ship production features efficiently while keeping code quality high.

The requirements for {job_title} at {company} align well with my background in modern frontend and CMS engineering. I would appreciate the opportunity to discuss how I can contribute to your team.

Sincerely,

{name}
{phone} | {email}
{linkedin}"""

        return {
            "resume_summary": summary,
            "tailored_bullets": bullets,
            "cover_letter": cover_letter
        }
