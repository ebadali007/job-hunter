"""
Autonomous Self-Healing Agent for Job Hunter AI.

Runs post-failure (or on-demand via `python scripts/self_heal.py --log data/last_run.log`):
1. Verifies syntax (`py_compile`) & automated tests (`tests/`).
2. Inspects `data/health_status.json` & failure logs to separate external credential blocks
   (e.g., Gmail App Password/IP rejection) from real code/scraper/AI regressions.
3. For real code/test failures, asks the AI cascade (Gemini / Groq) for a minimal,
   targeted JSON search-and-replace patch inside allowlisted source files.
4. Snapshots files before patching, verifies `py_compile` + `unittest` + `--smoke-test`
   100% pass after patching, and automatically rolls back if any check fails.
5. Writes a detailed report to `data/self_heal_report.md`.

Exit codes:
  0 -> Healthy OR verified code fix applied & tested successfully
  1 -> Unresolved code/test failure (safe rollback preserved)
  2 -> Code/tests are healthy, but an external credential/account issue needs user action
"""

import argparse
import compileall
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
from typing import Any, Dict, List, Optional, Tuple

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from ai_engine import (
    get_candidate_models,
    is_provider_in_cooldown,
    mark_provider_cooldown,
    parse_llm_json,
)
from config.settings import settings

ALLOWED_DIRS = ("scrapers/", "ai_engine/", "email_engine/", "generators/", "database/")
ALLOWED_FILES = ("config/settings.py", "run.py")
FORBIDDEN_FRAGMENTS = (".github/", "scripts/self_heal.py", "data/", ".env", "my_profile.json", "tests/")


def is_path_editable(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    if any(norm.startswith(f) or f in norm for f in FORBIDDEN_FRAGMENTS):
        return False
    if norm in ALLOWED_FILES:
        return True
    return any(norm.startswith(d) for d in ALLOWED_DIRS) and norm.endswith(".py")


def run_verification() -> Tuple[bool, str]:
    """Run full py_compile + unittest + --smoke-test."""
    py = sys.executable
    outputs: List[str] = []

    # 1. Bytecode compile check across source dirs
    ok_compile = compileall.compile_dir(str(BASE_DIR), maxlevels=4, quiet=1, rx=re.compile(r"(\.venv|__pycache__|\.git)"))
    if not ok_compile:
        return False, "py_compile failed on one or more files."
    outputs.append("[verify] py_compile: PASS")

    # 2. Unit tests
    t_proc = subprocess.run(
        [py, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    outputs.append(f"[verify] unittest rc={t_proc.returncode}\n{t_proc.stdout}\n{t_proc.stderr}")
    if t_proc.returncode != 0:
        return False, "\n".join(outputs)

    # 3. Smoke test
    s_proc = subprocess.run(
        [py, "run.py", "--smoke-test"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    outputs.append(f"[verify] smoke-test rc={s_proc.returncode}\n{s_proc.stdout}\n{s_proc.stderr}")
    if s_proc.returncode != 0:
        return False, "\n".join(outputs)

    return True, "\n".join(outputs)


def extract_referenced_files(text: str) -> List[str]:
    """Find repo Python file paths mentioned in tracebacks or test errors."""
    found: List[str] = []
    # Match Windows or POSIX paths ending in .py
    for m in re.finditer(r'([A-Za-z0-9_./\\-]+\.py)', text):
        raw = m.group(1).replace("\\", "/")
        for marker in ("scrapers/", "ai_engine/", "email_engine/", "generators/", "database/", "config/settings.py", "run.py"):
            idx = raw.find(marker)
            if idx != -1:
                rel = raw[idx:]
                if is_path_editable(rel) and (BASE_DIR / rel).exists() and rel not in found:
                    found.append(rel)
    return found[:4]


def ask_ai_for_patch(diagnostic_context: str, file_snippets: Dict[str, str]) -> Optional[Dict[str, Any]]:
    files_block = ""
    for rel, content in file_snippets.items():
        files_block += f"\n--- FILE: {rel} ---\n{content[:7000]}\n"

    prompt = f"""You are an expert Python Reliability Engineer repairing an automated job-hunting system.
Analyze the traceback/test failure and source files below, and produce a MINIMAL, SAFE JSON patch.

Rules:
- Only edit files from: {list(file_snippets.keys())}
- Each patch item must contain exact verbatim "search" substring from the file and "replace" string.
- Never alter secrets handling, GitHub workflows, or test files.
- Keep existing public function signatures compatible.

Failure Diagnostics:
{diagnostic_context[:4500]}

Relevant Source Files:
{files_block}

Respond with JSON ONLY:
{{
  "diagnosis": "<1-2 sentence root cause>",
  "patches": [
    {{
      "path": "<relative file path>",
      "search": "<exact substring currently in file>",
      "replace": "<fixed replacement substring>"
    }}
  ]
}}
"""

    # Try Gemini cascade
    if settings.GEMINI_API_KEY and len(settings.GEMINI_API_KEY) > 5 and not is_provider_in_cooldown("gemini"):
        for model in get_candidate_models("gemini", settings.GEMINI_MODEL):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.GEMINI_API_KEY}"
                resp = requests.post(
                    url,
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.1, "response_mime_type": "application/json"},
                    },
                    timeout=25,
                )
                if resp.status_code == 200:
                    txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = parse_llm_json(txt)
                    if parsed and isinstance(parsed.get("patches"), list):
                        return parsed
                elif resp.status_code == 429:
                    mark_provider_cooldown("gemini", 65.0, model=model)
                elif resp.status_code in (500, 502, 503, 504):
                    mark_provider_cooldown("gemini", 120.0, model=model)
            except Exception as e:
                print(f"[SelfHeal] Gemini ({model}) notice: {e}")

    # Try Groq cascade
    if settings.GROQ_API_KEY and len(settings.GROQ_API_KEY) > 5 and not is_provider_in_cooldown("groq"):
        for model in get_candidate_models("groq", settings.GROQ_MODEL):
            try:
                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                    },
                    timeout=25,
                )
                if resp.status_code == 200:
                    parsed = parse_llm_json(resp.json()["choices"][0]["message"]["content"])
                    if parsed and isinstance(parsed.get("patches"), list):
                        return parsed
                elif resp.status_code == 429:
                    mark_provider_cooldown("groq", 35.0, model=model)
            except Exception as e:
                print(f"[SelfHeal] Groq ({model}) notice: {e}")

    return None


def apply_and_verify_patches(patch_plan: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    patches = patch_plan.get("patches") or []
    if not patches:
        return False, [], "AI returned empty patch list."

    backups: Dict[Path, str] = {}
    applied_files: List[str] = []

    try:
        for p in patches:
            rel = str(p.get("path", "")).replace("\\", "/").lstrip("./")
            search = p.get("search", "")
            replace = p.get("replace", "")

            if not is_path_editable(rel):
                raise ValueError(f"Disallowed patch target: {rel}")
            if not search or search == replace:
                raise ValueError(f"Invalid empty/no-op search block for {rel}")

            target_path = BASE_DIR / rel
            if not target_path.exists():
                raise FileNotFoundError(f"Missing target file: {rel}")

            original = target_path.read_text(encoding="utf-8")
            if target_path not in backups:
                backups[target_path] = original

            if original.count(search) != 1:
                raise ValueError(f"Search block did not uniquely match in {rel} (matches={original.count(search)})")

            updated = original.replace(search, replace, 1)
            target_path.write_text(updated, encoding="utf-8")
            if rel not in applied_files:
                applied_files.append(rel)

        verified, verify_log = run_verification()
        if not verified:
            for path, old_content in backups.items():
                path.write_text(old_content, encoding="utf-8")
            return False, [], f"Verification failed after patch; rolled back.\n{verify_log}"

        return True, applied_files, verify_log
    except Exception as e:
        for path, old_content in backups.items():
            path.write_text(old_content, encoding="utf-8")
        return False, [], f"Patch application error; rolled back cleanly: {e}"


def write_report(title: str, status: str, details: str) -> None:
    report_path = settings.DATA_DIR / "self_heal_report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    body = f"# {title}\n\n**Status:** `{status}`\n\n{details}\n"
    report_path.write_text(body, encoding="utf-8")
    print(body)


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous Self-Healing Diagnostics & Repair")
    parser.add_argument("--log", default=str(settings.DATA_DIR / "last_run.log"), help="Path to last run log")
    args = parser.parse_args()

    log_path = Path(args.log)
    log_text = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.exists() else ""

    health_path = settings.DATA_DIR / "health_status.json"
    health: Dict[str, Any] = {}
    if health_path.exists():
        try:
            health = json.loads(health_path.read_text(encoding="utf-8"))
        except Exception:
            health = {}

    tests_ok, verify_log = run_verification()
    has_crash = bool(health.get("crash")) or ("Traceback (most recent call last)" in log_text)
    email_cat = health.get("email_error_category", "")

    # Case 1: Tests pass and no Python crash — check if email credential/IP block occurred
    if tests_ok and not has_crash:
        if email_cat in ("gmail_smtp_login_blocked", "smtp_not_configured", "smtp_connection_error", "email_dispatch_failed"):
            write_report(
                "Job Hunter Alert: Email Delivery Needs Account/Transport Update",
                "EXTERNAL_EMAIL_BLOCK",
                (
                    f"Codebase & unit tests are **100% healthy**, and jobs were scraped + PDFs were generated, "
                    f"but email delivery failed (`{email_cat}`: `{health.get('email_error_reason', '')}`).\n\n"
                    f"### How to Fix Permanently (Choose Any One):\n"
                    f"1. **Refresh Gmail App Password & Approve Security Alert:** Check Gmail (`Security alerts` -> approve sign-in if prompted), generate a fresh 16-character App Password in Google Account Security, and update GitHub Secret `GMAIL_APP_PASSWORD`.\n"
                    f"2. **Recommended Cloud-Proof Backup (`RESEND_API_KEY`):** Add a free Resend API key (3,000 emails/month over HTTPS port 443, never blocked by Gmail datacenter IP checks) as GitHub Secret `RESEND_API_KEY`.\n"
                    f"3. **Download Today's Pack Directly:** Your tailored CV & Cover Letter PDFs and `data/latest_digest.md` are available in the GitHub Actions run Summary & Artifacts."
                ),
            )
            return 2

        write_report("Job Hunter Self-Check", "HEALTHY", "All automated unit tests, syntax checks, and smoke tests passed.")
        return 0

    # Case 2: Real code crash or failing unit test -> Attempt autonomous AI repair & verification
    diag_context = (
        f"Health JSON:\n{json.dumps(health, indent=2)}\n\n"
        f"Verification Output:\n{verify_log}\n\n"
        f"Last Run Log Tail:\n{log_text[-3500:]}"
    )
    candidate_files = extract_referenced_files(diag_context)
    if not candidate_files:
        candidate_files = ["scrapers/orchestrator.py", "run.py"]

    snippets: Dict[str, str] = {}
    for rel in candidate_files:
        p = BASE_DIR / rel
        if p.exists():
            snippets[rel] = p.read_text(encoding="utf-8", errors="ignore")

    patch_plan = ask_ai_for_patch(diag_context, snippets)
    if not patch_plan:
        write_report(
            "Job Hunter Self-Heal Failed",
            "NEEDS_MANUAL_FIX",
            f"Detected code/test failure, but AI repair returned no candidate patch.\n\n```\n{diag_context[-2500:]}\n```",
        )
        return 1

    ok, patched_files, result_log = apply_and_verify_patches(patch_plan)
    if ok:
        write_report(
            "Job Hunter Self-Healed Automatically",
            "SELF_HEALED",
            (
                f"**Diagnosis:** {patch_plan.get('diagnosis', 'N/A')}\n\n"
                f"**Patched & Verified Files:** {', '.join(f'`{f}`' for f in patched_files)}\n\n"
                f"All syntax checks, unit tests, and smoke tests passed after applying the fix."
            ),
        )
        return 0

    write_report(
        "Job Hunter Self-Heal Rolled Back",
        "ROLLBACK_PRESERVED",
        f"**Diagnosis:** {patch_plan.get('diagnosis', 'N/A')}\n\n**Verification Result:**\n```\n{result_log[-2500:]}\n```",
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
