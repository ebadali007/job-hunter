import requests
from typing import Dict, Any, Optional
from config.settings import settings
from ai_engine import (
    get_candidate_models,
    is_provider_in_cooldown,
    mark_provider_cooldown,
    parse_llm_json,
)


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
        and personalized cover letter body (without duplicate sign-off).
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
You are an expert Technical Career Coach and ATS Optimization Specialist.
Tailor a truthful, ATS-optimized Resume Summary, bullet points, and Cover Letter body for this application.
IMPORTANT RULES:
- Do NOT invent fake metrics, fake percentages, fake companies, or claim "Senior" level (candidate is Junior-to-Mid, BS Software Engineering in progress 2023-2027, 3+ YOE freelance & agency).
- Do NOT include a closing signature ("Sincerely, ...") in "cover_letter" — the PDF template adds the signature block automatically.
- Keep cover_letter to 3 concise paragraphs so it fits cleanly on 1 page.

Applicant: {name}
Target Role: {job_title}
Target Company: {company}

Job Description Excerpt:
{job_desc[:2500]}

Applicant CV Details:
{cv_text[:3000]}

Respond with valid JSON ONLY:
{{
  "resume_summary": "<2-3 concise sentences tailored to {job_title} emphasizing truthful matching skills>",
  "tailored_bullets": [
    "<Truthful experience bullet aligned with {company}'s stack>",
    "<Truthful experience bullet 2>",
    "<Truthful experience bullet 3>"
  ],
  "cover_letter": "<3 concise paragraphs addressed to Hiring Team at {company}, highlighting relevant React/Next.js/TypeScript/WordPress experience. Do NOT add Sincerely or signature at the end.>"
}}
"""
        for model in get_candidate_models("gemini", self.gemini_model):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.gemini_key}"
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
                        mark_provider_cooldown("gemini", 65.0, model=model)
                    elif resp.status_code in (500, 502, 503, 504):
                        mark_provider_cooldown("gemini", 120.0, model=model)
                    elif resp.status_code in (401, 403):
                        mark_provider_cooldown("gemini", 600.0)
                        return None
                    elif resp.status_code in (400, 404):
                        mark_provider_cooldown("gemini", 600.0, model=model)
                    print(f"[DocumentTailor] Gemini ({model}) HTTP {resp.status_code}: {resp.text[:160]}")
            except Exception as e:
                print(f"[DocumentTailor] Gemini ({model}) tailoring notice: {e}")
        return None

    def _tailor_via_groq(self, job_title: str, company: str, job_desc: str, cv_text: str) -> Optional[Dict[str, Any]]:
        profile = settings.get_profile()
        name = profile.get("name", settings.CANDIDATE_NAME)

        prompt = f"""
Tailor a truthful ATS Resume Summary and 3-paragraph Cover Letter body for:
Applicant: {name} (Frontend & CMS Software Engineer, 3+ YOE freelance/agency, BS SE 2023-2027)
Job: {job_title} at {company}
JD: {job_desc[:2000]}
CV: {cv_text[:2500]}

Rules:
- Do NOT invent fake metrics or claim Senior title.
- Do NOT include "Sincerely" or signature at the end of cover_letter (added by template).

Output JSON ONLY with keys "resume_summary", "tailored_bullets" (array of 3 strings), "cover_letter".
"""
        for model in get_candidate_models("groq", self.groq_model):
            try:
                headers = {"Authorization": f"Bearer {self.groq_key}", "Content-Type": "application/json"}
                payload = {
                    "model": model,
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
                        mark_provider_cooldown("groq", 35.0, model=model)
                    elif resp.status_code in (500, 502, 503, 504):
                        mark_provider_cooldown("groq", 90.0, model=model)
                    elif resp.status_code in (401, 403):
                        mark_provider_cooldown("groq", 600.0)
                        return None
                    elif resp.status_code in (400, 404):
                        mark_provider_cooldown("groq", 600.0, model=model)
                    print(f"[DocumentTailor] Groq ({model}) HTTP {resp.status_code}: {resp.text[:160]}")
            except Exception as e:
                print(f"[DocumentTailor] Groq ({model}) tailoring notice: {e}")
        return None

    def _local_tailor(self, job_title: str, company: str, job_desc: str) -> Dict[str, Any]:
        summary = (
            f"Frontend &amp; CMS Software Engineer with 3+ years of hands-on freelance and agency experience building "
            f"responsive web applications, custom WordPress/WooCommerce platforms, and modern user interfaces tailored for "
            f"<strong>{job_title}</strong> at <strong>{company}</strong>. Skilled in React.js, Next.js, TypeScript, "
            f"Tailwind CSS, PHP, and RESTful APIs with a focus on clean component architecture and Core Web Vitals."
        )

        bullets = [
            f"Build and ship responsive web applications and reusable UI components using React.js, Next.js, TypeScript, and Tailwind CSS aligned with {company}'s stack.",
            "Integrate third-party RESTful APIs and client-side state management (Redux Toolkit, Zustand) with clean error handling and loading states.",
            "Develop custom WordPress themes, WooCommerce storefronts, and Headless CMS integrations optimized for Core Web Vitals and Technical SEO."
        ]

        cover_letter = f"""Dear Hiring Team at {company},

I am writing to express my interest in the {job_title} position at {company}. As a Frontend and CMS Software Engineer with 3+ years of hands-on freelance and agency experience in React.js, Next.js, TypeScript, Tailwind CSS, WordPress, and PHP, I focus on building fast, accessible, and maintainable web applications.

In my recent work, I have built responsive user interfaces, integrated RESTful APIs with Redux Toolkit and Zustand, and delivered custom WordPress and WooCommerce platforms tuned for Core Web Vitals and Technical SEO. I collaborate effectively in remote workflows using Git/GitHub, Vercel, Jira, and Loom.

The requirements for {job_title} at {company} align closely with my frontend and CMS engineering background. I would welcome the opportunity to discuss how I can contribute to your team."""

        return {
            "resume_summary": summary,
            "tailored_bullets": bullets,
            "cover_letter": cover_letter
        }
