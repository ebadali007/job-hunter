import base64
import smtplib
import socket
import ssl
import time
import os
import json
import html
import datetime
import requests
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from typing import List, Dict, Any, Optional, Tuple
from config.settings import settings


def _create_ipv4_connection(host: str, port: int, timeout: float, source_address=None) -> socket.socket:
    """Resolve IPv4 addresses first to avoid broken/un-PTR'd IPv6 drops on cloud runners."""
    if timeout is not None and not timeout:
        raise ValueError("Non-blocking socket (timeout=0) is not supported")
    last_err: Optional[Exception] = None
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        for af, socktype, proto, _, sa in infos:
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                if timeout is not None:
                    sock.settimeout(timeout)
                if source_address:
                    sock.bind(source_address)
                sock.connect(sa)
                return sock
            except OSError as err:
                last_err = err
                if sock is not None:
                    sock.close()
    except OSError as err:
        last_err = err
    if last_err is not None:
        return socket.create_connection((host, port), timeout, source_address)
    return socket.create_connection((host, port), timeout, source_address)


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _create_ipv4_connection(host, port, timeout, self.source_address)


class _IPv4SMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        sock = _create_ipv4_connection(host, port, timeout, self.source_address)
        return self.context.wrap_socket(sock, server_hostname=self._host)


class EmailDigestSender:
    def __init__(self):
        self.smtp_server = "smtp.gmail.com"
        self.smtp_port = 587
        self.smtp_ssl_port = 465
        self.username = (settings.GMAIL_USER or "").strip()
        self.password = (settings.GMAIL_APP_PASSWORD or "").replace(" ", "").strip()
        self.last_error_reason: str = ""
        self.last_error_category: str = ""

        recips = []
        for e in [settings.CANDIDATE_EMAIL, settings.NOTIFY_EMAIL, self.username]:
            if e and e.strip() and e.strip() not in recips:
                recips.append(e.strip())
        self.recipients = recips
        self.recipient = ", ".join(recips)

    def is_configured(self) -> bool:
        return bool(self.username and self.password and len(self.password) >= 16)

    def has_any_delivery_channel(self) -> bool:
        return (
            self.is_configured()
            or bool(settings.RESEND_API_KEY.strip())
            or bool(settings.BREVO_API_KEY.strip())
        )

    def _smtp_login_resilient(self, server: smtplib.SMTP) -> None:
        """
        Try standard smtplib login first; if Gmail abruptly disconnects during AUTH PLAIN
        from cloud IPs, retry with explicit AUTH LOGIN on a fresh socket in caller.
        """
        try:
            server.login(self.username, self.password)
        except smtplib.SMTPAuthenticationError:
            raise
        except smtplib.SMTPServerDisconnected:
            raise

    def _smtp_auth_login_only(self, server: smtplib.SMTP) -> None:
        """Force AUTH LOGIN mechanism explicitly (bypasses AUTH PLAIN)."""
        server.ehlo_or_helo_if_needed()
        (code, resp) = server.docmd("AUTH", "LOGIN " + base64.b64encode(self.username.encode("utf-8")).decode("ascii"))
        if code != 334:
            raise smtplib.SMTPAuthenticationError(code, resp)
        (code, resp) = server.docmd(base64.b64encode(self.password.encode("utf-8")).decode("ascii"))
        if code not in (235, 503):
            raise smtplib.SMTPAuthenticationError(code, resp)

    def _dispatch_smtp(self, msg: MIMEMultipart, timeout: int = 60) -> Tuple[bool, str]:
        """
        Try implicit TLS (465) then STARTTLS (587) over IPv4 with retry & AUTH LOGIN fallback.
        Returns (success, failed_stage).
        """
        if not self.is_configured():
            self.last_error_category = "smtp_not_configured"
            self.last_error_reason = "Gmail credentials missing or <16 chars"
            return False, "config"

        ctx = ssl.create_default_context()
        transports = [
            ("ssl_465_plain", False, lambda: _IPv4SMTP_SSL(self.smtp_server, self.smtp_ssl_port, local_hostname="jobhunter.local", timeout=timeout, context=ctx)),
            ("starttls_587_plain", True, lambda: _IPv4SMTP(self.smtp_server, self.smtp_port, local_hostname="jobhunter.local", timeout=timeout)),
            ("ssl_465_auth_login", False, lambda: _IPv4SMTP_SSL(self.smtp_server, self.smtp_ssl_port, local_hostname="jobhunter.local", timeout=timeout, context=ctx)),
            ("starttls_587_auth_login", True, lambda: _IPv4SMTP(self.smtp_server, self.smtp_port, local_hostname="jobhunter.local", timeout=timeout)),
        ]

        last_stage = "unknown"
        last_exc_str = ""
        for idx, (mode, use_starttls, factory) in enumerate(transports):
            if idx > 0:
                time.sleep(min(2 * idx + 1, 6))
            stage = "connect"
            try:
                with factory() as server:
                    if use_starttls:
                        stage = "ehlo_pre_tls"
                        server.ehlo()
                        stage = "starttls"
                        server.starttls(context=ctx)
                        stage = "ehlo_post_tls"
                        server.ehlo()
                    else:
                        stage = "ehlo"
                        server.ehlo()
                    stage = "login"
                    if mode.endswith("auth_login"):
                        self._smtp_auth_login_only(server)
                    else:
                        self._smtp_login_resilient(server)
                    stage = "send_message"
                    server.send_message(msg, to_addrs=self.recipients)
                self.last_error_reason = ""
                self.last_error_category = ""
                return True, ""
            except Exception as e:
                last_stage = stage
                last_exc_str = f"{type(e).__name__}: {e}"
                print(f"[EmailDigestSender] Transport {mode} failed at stage '{stage}': {last_exc_str}")

        self.last_error_reason = f"stage={last_stage} ({last_exc_str})"
        if last_stage == "login":
            self.last_error_category = "gmail_smtp_login_blocked"
        elif last_stage in ("connect", "starttls"):
            self.last_error_category = "smtp_connection_error"
        else:
            self.last_error_category = f"smtp_{last_stage}_error"
        return False, last_stage

    def _collect_attachments(self, top_jobs: List[Dict[str, Any]], max_raw_bytes: int = 17 * 1024 * 1024) -> List[Tuple[str, bytes]]:
        files: List[Tuple[str, bytes]] = []
        total_bytes = 0
        for job in top_jobs:
            for file_path in [job.get("tailored_cv_path"), job.get("tailored_cl_path")]:
                if file_path and os.path.exists(file_path):
                    try:
                        fsize = os.path.getsize(file_path)
                        if total_bytes + fsize > max_raw_bytes:
                            print(f"[EmailDigestSender] Attachment size cap reached, skipping {file_path}")
                            continue
                        with open(file_path, "rb") as f:
                            files.append((os.path.basename(file_path), f.read()))
                        total_bytes += fsize
                    except Exception as ex:
                        print(f"[EmailDigestSender] Warning reading attachment {file_path}: {ex}")
        return files

    def _build_digest_message(
        self,
        top_jobs: List[Dict[str, Any]],
        today_str: str,
        include_attachments: bool = True,
        part_label: str = "",
    ) -> Tuple[MIMEMultipart, int, int]:
        msg = MIMEMultipart("mixed")
        suffix = f" ({part_label})" if part_label else ""
        msg["Subject"] = (
            f"🎯 {len(top_jobs)} Fresh Matching Jobs + Tailored CVs & Cover Letters{suffix} — {today_str}"
        )
        msg["From"] = f"Global Job Hunter AI <{self.username}>"
        msg["To"] = self.recipient

        html_body = self._build_html_report(top_jobs, today_str, include_attachments=include_attachments)
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        total_bytes = 0
        attached_count = 0
        if include_attachments:
            for fname, raw in self._collect_attachments(top_jobs):
                part = MIMEApplication(raw, _subtype="pdf", Name=fname)
                part["Content-Disposition"] = f'attachment; filename="{fname}"'
                msg.attach(part)
                total_bytes += len(raw)
                attached_count += 1

        return msg, attached_count, total_bytes

    def _send_via_resend_api(self, top_jobs: List[Dict[str, Any]], today_str: str) -> bool:
        api_key = (settings.RESEND_API_KEY or "").strip()
        if not api_key or not self.recipients:
            return False
        try:
            html_body = self._build_html_report(top_jobs, today_str, include_attachments=True)
            attachments = [
                {"filename": fname, "content": base64.b64encode(raw).decode("ascii")}
                for fname, raw in self._collect_attachments(top_jobs, max_raw_bytes=20 * 1024 * 1024)
            ]
            payload = {
                "from": settings.RESEND_FROM,
                "to": self.recipients,
                "subject": f"🎯 {len(top_jobs)} Fresh Matching Jobs + Tailored CVs & Cover Letters — {today_str}",
                "html": html_body,
            }
            if attachments:
                payload["attachments"] = attachments
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=30,
            )
            if 200 <= resp.status_code < 300:
                print(f"[EmailDigestSender] Daily report sent via Resend HTTPS API to {self.recipient} ({len(top_jobs)} jobs).")
                self.last_error_reason = ""
                self.last_error_category = ""
                return True
            print(f"[EmailDigestSender] Resend API HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[EmailDigestSender] Resend API notice: {e}")
        return False

    def _send_via_brevo_api(self, top_jobs: List[Dict[str, Any]], today_str: str) -> bool:
        api_key = (settings.BREVO_API_KEY or "").strip()
        if not api_key or not self.recipients:
            return False
        try:
            sender_email = self.username or settings.CANDIDATE_EMAIL
            html_body = self._build_html_report(top_jobs, today_str, include_attachments=True)
            attachments = [
                {"name": fname, "content": base64.b64encode(raw).decode("ascii")}
                for fname, raw in self._collect_attachments(top_jobs, max_raw_bytes=15 * 1024 * 1024)
            ]
            payload: Dict[str, Any] = {
                "sender": {"name": "Global Job Hunter AI", "email": sender_email},
                "to": [{"email": r} for r in self.recipients],
                "subject": f"🎯 {len(top_jobs)} Fresh Matching Jobs + Tailored CVs & Cover Letters — {today_str}",
                "htmlContent": html_body,
            }
            if attachments:
                payload["attachment"] = attachments
            resp = requests.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=30,
            )
            if 200 <= resp.status_code < 300:
                print(f"[EmailDigestSender] Daily report sent via Brevo HTTPS API to {self.recipient} ({len(top_jobs)} jobs).")
                self.last_error_reason = ""
                self.last_error_category = ""
                return True
            print(f"[EmailDigestSender] Brevo API HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[EmailDigestSender] Brevo API notice: {e}")
        return False

    def _send_webhook_alerts(self, top_jobs: List[Dict[str, Any]], today_str: str, email_ok: bool) -> None:
        lines = [
            f"🎯 Job Hunter AI — {len(top_jobs)} Jobs ({today_str})",
            f"Email Status: {'Delivered' if email_ok else 'SMTP Blocked - check GitHub Actions / latest_digest.md'}",
            "",
        ]
        for idx, j in enumerate(top_jobs[:10], start=1):
            lines.append(f"{idx:02d}. [{j.get('match_score', 0)}%] {j.get('title')} @ {j.get('company')} -> {j.get('apply_url')}")
        text_msg = "\n".join(lines)[:3500]

        if settings.NTFY_TOPIC.strip():
            try:
                requests.post(
                    f"https://ntfy.sh/{settings.NTFY_TOPIC.strip()}",
                    data=text_msg.encode("utf-8"),
                    headers={"Title": f"Job Hunter: {len(top_jobs)} Jobs Ready"},
                    timeout=10,
                )
            except Exception:
                pass

        if settings.DISCORD_WEBHOOK_URL.strip():
            try:
                requests.post(settings.DISCORD_WEBHOOK_URL.strip(), json={"content": text_msg[:1950]}, timeout=10)
            except Exception:
                pass

        if settings.TELEGRAM_BOT_TOKEN.strip() and settings.TELEGRAM_CHAT_ID.strip():
            try:
                requests.post(
                    f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN.strip()}/sendMessage",
                    json={"chat_id": settings.TELEGRAM_CHAT_ID.strip(), "text": text_msg[:4000]},
                    timeout=10,
                )
            except Exception:
                pass

    def write_markdown_digest(self, top_jobs: List[Dict[str, Any]], today_str: str) -> str:
        """Persist human-readable Markdown digest to data/latest_digest.md for GitHub Summary & fallback viewing."""
        out_path = settings.DATA_DIR / "latest_digest.md"
        lines = [
            f"# 🎯 Job Hunter Daily Pack ({len(top_jobs)} Jobs) — {today_str}",
            "",
            "| # | Score | Age | Title | Company | Location | Apply |",
            "|---:|---:|---:|---|---|---|---|",
        ]
        for idx, job in enumerate(top_jobs, start=1):
            age = job.get("age_hours")
            age_s = f"{age}h" if age is not None else "n/a"
            title = str(job.get("title", "")).replace("|", "/")
            comp = str(job.get("company", "")).replace("|", "/")
            loc = str(job.get("location", "Remote")).replace("|", "/")
            url = str(job.get("apply_url", "#"))
            bucket = str(job.get("region_bucket") or ("🇵🇰 Pakistan Remote" if "pakistan" in loc.lower() else "🌍 Global (Accepts Pakistan)"))
            lines.append(f"| {idx:02d} | {int(job.get('match_score', 0))}% | {age_s} | {title} | {comp} | {bucket} ({loc}) | [Apply Link]({url}) |")

        lines.append("")
        for idx, job in enumerate(top_jobs, start=1):
            cl = (job.get("tailored_cover_letter_text") or "").strip()
            cv_f = os.path.basename(job["tailored_cv_path"]) if job.get("tailored_cv_path") else "n/a"
            cl_f = os.path.basename(job["tailored_cl_path"]) if job.get("tailored_cl_path") else "n/a"
            lines.extend([
                f"## {idx:02d}. {job.get('title')} @ {job.get('company')} ({job.get('match_score', 0)}%)",
                f"- **Apply URL:** {job.get('apply_url')}",
                f"- **PDFs:** `{cv_f}` • `{cl_f}`",
                "",
            ])
            if cl:
                lines.extend(["**Cover Letter:**", "", cl, ""])

        out_path.write_text("\n".join(lines), encoding="utf-8")
        return str(out_path)

    def send_daily_digest(self, top_jobs: List[Dict[str, Any]]) -> bool:
        """
        Sends Daily Curated Job Report email with HTML summary and individual
        tailored CV + Cover Letter PDFs attached for EVERY single job in top_jobs.
        Falls back cleanly through SMTP SSL/STARTTLS (PLAIN & LOGIN) -> split batches -> HTML-only -> HTTPS APIs (Resend/Brevo).
        """
        if not top_jobs:
            print("[EmailDigestSender] No new matched jobs to report today.")
            return False

        today_str = datetime.datetime.now().strftime("%d %b %Y")
        self.write_markdown_digest(top_jobs, today_str)

        delivered = False
        if self.is_configured():
            msg, attached_count, total_bytes = self._build_digest_message(top_jobs, today_str, include_attachments=True)
            ok, failed_stage = self._dispatch_smtp(msg, timeout=60)
            if ok:
                mb = round(total_bytes / (1024 * 1024), 2)
                print(
                    f"[EmailDigestSender] Daily report sent to {self.recipient} "
                    f"({len(top_jobs)} jobs, {attached_count} PDFs attached, {mb} MB)."
                )
                delivered = True

            if not delivered and failed_stage == "send_message" and len(top_jobs) > 5:
                print("[EmailDigestSender] Retrying by splitting attachments into 2 smaller emails...")
                mid = len(top_jobs) // 2
                chunks = [("Part 1/2", top_jobs[:mid]), ("Part 2/2", top_jobs[mid:])]
                all_chunks_ok = True
                for label, chunk in chunks:
                    c_msg, _, _ = self._build_digest_message(chunk, today_str, include_attachments=True, part_label=label)
                    c_ok, _ = self._dispatch_smtp(c_msg, timeout=60)
                    if not c_ok:
                        all_chunks_ok = False
                        break
                if all_chunks_ok:
                    print(f"[EmailDigestSender] Daily report sent in 2 batches to {self.recipient} ({len(top_jobs)} jobs).")
                    delivered = True

            if not delivered and failed_stage == "send_message":
                print("[EmailDigestSender] Retrying HTML digest without PDF attachments (PDFs available in GitHub Actions Artifacts)...")
                no_att_msg, _, _ = self._build_digest_message(top_jobs, today_str, include_attachments=False)
                ok_no_att, _ = self._dispatch_smtp(no_att_msg, timeout=60)
                if ok_no_att:
                    print(f"[EmailDigestSender] Daily HTML report (without attachments) sent to {self.recipient} ({len(top_jobs)} jobs).")
                    delivered = True
        else:
            print("[EmailDigestSender] Gmail SMTP credentials not set. Trying HTTPS email fallbacks if configured...")

        if not delivered:
            delivered = self._send_via_resend_api(top_jobs, today_str) or self._send_via_brevo_api(top_jobs, today_str)

        self._send_webhook_alerts(top_jobs, today_str, email_ok=delivered)

        if not delivered:
            print(f"[EmailDigestSender] Failed to send email across all configured transports ({self.last_error_reason or 'no transport succeeded'}).")
        return delivered

    def send_recruiter_alert(self, reply: Dict[str, Any]) -> bool:
        """Sends instant high-priority alert when an interview/recruiter email is detected."""
        if not self.is_configured():
            return False

        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"🚨 URGENT: Recruiter Reply / Interview Invitation from {reply.get('sender_name') or reply.get('sender_email')}"
        msg["From"] = f"Job Hunter Alert <{self.username}>"
        msg["To"] = self.recipient

        html_doc = f"""
        <html>
        <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background:#0f172a; color:#f8fafc; padding:24px;">
            <div style="max-width:600px; margin:0 auto; background:#1e293b; border-radius:12px; padding:24px; border:1px solid #334155;">
                <h2 style="color:#38bdf8; margin-top:0;">⚡ Recruiter Response Detected!</h2>
                <p style="font-size:15px; color:#94a3b8;">A potential interview invitation or recruiter message was received:</p>
                <div style="background:#0f172a; padding:16px; border-radius:8px; border-left:4px solid #38bdf8; margin:20px 0;">
                    <p style="margin:4px 0;"><b>From:</b> {html.escape(str(reply.get('sender_name', '')))} &lt;{html.escape(str(reply.get('sender_email', '')))}&gt;</p>
                    <p style="margin:4px 0;"><b>Subject:</b> {html.escape(str(reply.get('subject', '')))}</p>
                    <p style="margin:4px 0;"><b>Classification:</b> <span style="background:#0369a1; padding:2px 8px; border-radius:4px; font-size:12px;">{html.escape(str(reply.get('sentiment', '')).upper())}</span></p>
                    <hr style="border:0; border-top:1px solid #334155; margin:12px 0;">
                    <p style="margin:4px 0; font-size:14px; color:#cbd5e1;"><b>Snippet:</b><br/>{html.escape(str(reply.get('body_snippet', '')))}</p>
                </div>
            </div>
        </body>
        </html>
        """
        msg.attach(MIMEText(html_doc, "html", "utf-8"))

        ok, _ = self._dispatch_smtp(msg, timeout=30)
        return ok

    def _build_html_report(
        self,
        jobs: List[Dict[str, Any]],
        today_str: str,
        include_attachments: bool = True,
    ) -> str:
        run_id = os.getenv("GITHUB_RUN_ID", "").strip()
        repo = os.getenv("GITHUB_REPOSITORY", "").strip()
        artifacts_banner = ""
        if not include_attachments and run_id and repo:
            run_url = html.escape(f"https://github.com/{repo}/actions/runs/{run_id}")
            artifacts_banner = f"""
            <div style="background:#1e293b; border:1px solid #f59e0b; border-radius:8px; padding:12px 16px; margin-bottom:20px; font-size:13px; color:#fde68a;">
                📎 <b>Note:</b> Gmail rejected large PDF attachments from the cloud runner, so all tailored CV &amp; Cover Letter PDFs were saved as a ZIP in GitHub Actions:
                <a href="{run_url}" style="color:#38bdf8; font-weight:bold;">Download daily-tailored-cv-pack ZIP →</a>
            </div>
            """

        job_cards_html = ""
        for idx, job in enumerate(jobs, start=1):
            num_label = f"{idx:02d}"
            reasons = job.get("match_reasons", "[]")
            if isinstance(reasons, str):
                try:
                    reasons = json.loads(reasons)
                except Exception:
                    reasons = [reasons]
            reasons_html = "".join(
                [f"<li style='margin-bottom:4px;'>{html.escape(str(r))}</li>" for r in (reasons or [])[:3]]
            )

            score = int(job.get("match_score", 0))
            score_color = "#10b981" if score >= 80 else ("#3b82f6" if score >= 65 else "#f59e0b")

            title = html.escape(str(job.get("title", "Untitled")))
            company = html.escape(str(job.get("company", "Unknown")))
            location = html.escape(str(job.get("location", "Remote")))
            salary = html.escape(str(job.get("salary", "Competitive")))
            source = html.escape(str(job.get("source", "")).upper())
            apply_url = html.escape(str(job.get("apply_url", "#")))
            age_hours = job.get("age_hours")
            age_badge = f"🕒 Posted {age_hours}h ago" if age_hours is not None else "🕒 Fresh"
            bucket = html.escape(str(job.get("region_bucket") or ("🇵🇰 Pakistan Remote" if "pakistan" in str(job.get("location", "")).lower() else "🌍 Global (Accepts Pakistan)")))

            cv_name = html.escape(os.path.basename(job["tailored_cv_path"])) if job.get("tailored_cv_path") else "Not generated"
            cl_name = html.escape(os.path.basename(job["tailored_cl_path"])) if job.get("tailored_cl_path") else "Not generated"

            cl_preview = ""
            raw_cl = (job.get("tailored_cover_letter_text") or "").strip()
            if raw_cl:
                cl_html = html.escape(raw_cl).replace("\n", "<br/>")
                cl_preview = f"""
                <div style="background:#0f172a; border:1px solid #1e293b; border-radius:6px; padding:10px 14px; margin-top:10px;">
                    <p style="margin:0 0 6px 0; font-size:11px; font-weight:bold; color:#38bdf8; text-transform:uppercase;">📝 Copy-Paste Cover Letter (Also Attached as PDF):</p>
                    <p style="margin:0; font-size:12px; color:#cbd5e1; line-height:1.5;">{cl_html}</p>
                </div>
                """

            job_cards_html += f"""
            <div style="background:#1e293b; border:1px solid #334155; border-radius:10px; padding:20px; margin-bottom:20px;">
                <table width="100%" cellpadding="0" cellspacing="0" border="0">
                    <tr>
                        <td style="vertical-align:top;">
                            <span style="display:inline-block; background:#0f172a; color:#38bdf8; font-weight:700; font-size:12px; padding:3px 9px; border-radius:4px; margin-bottom:6px;">
                                JOB #{num_label} • {bucket} • {source} • {age_badge}
                            </span>
                            <h3 style="margin:4px 0 0 0; font-size:18px; color:#f8fafc;">{title}</h3>
                            <p style="margin:4px 0 0 0; color:#38bdf8; font-weight:600; font-size:14px;">{company} • <span style="color:#94a3b8; font-weight:normal;">{location}</span></p>
                        </td>
                        <td align="right" style="vertical-align:top; white-space:nowrap;">
                            <div style="background:{score_color}; color:#ffffff; font-weight:bold; font-size:14px; padding:6px 12px; border-radius:20px; display:inline-block;">
                                {score}% Match
                            </div>
                        </td>
                    </tr>
                </table>

                <p style="margin:10px 0 6px 0; font-size:13px; color:#a5b4fc;">💰 <b>Salary:</b> {salary}</p>

                <div style="background:#0f172a; border-radius:6px; padding:12px 16px; margin:10px 0;">
                    <p style="margin:0 0 6px 0; font-size:12px; font-weight:bold; color:#94a3b8; text-transform:uppercase;">Why It Matches Your CV:</p>
                    <ul style="margin:0; padding-left:18px; font-size:13px; color:#cbd5e1;">
                        {reasons_html}
                    </ul>
                </div>

                <div style="background:#0c1b33; border:1px solid #1d4ed8; border-radius:6px; padding:10px 14px; margin:10px 0; font-size:12px; color:#bfdbfe;">
                    <b>📎 Attached Files for Job #{num_label}:</b><br/>
                    • CV: <code>{cv_name}</code><br/>
                    • Cover Letter: <code>{cl_name}</code>
                </div>

                {cl_preview}

                <div style="margin-top:14px;">
                    <a href="{apply_url}" target="_blank" style="background:#2563eb; color:#ffffff; text-decoration:none; padding:10px 18px; border-radius:6px; font-size:13px; font-weight:700; display:inline-block;">
                        Apply Now (Job #{num_label}) →
                    </a>
                </div>
            </div>
            """

        return f"""
        <!DOCTYPE html>
        <html>
        <head><meta charset="utf-8"></head>
        <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background-color:#0b1120; color:#f8fafc; margin:0; padding:24px;">
            <div style="max-width:740px; margin:0 auto;">
                <div style="text-align:center; padding-bottom:20px; border-bottom:1px solid #334155; margin-bottom:22px;">
                    <h1 style="color:#38bdf8; margin:0 0 8px 0; font-size:24px;">🎯 Daily Fresh Jobs Pack ({len(jobs)} New Jobs)</h1>
                    <p style="color:#94a3b8; margin:0; font-size:14px;">{today_str} • Strict &lt;24h Fresh • Pakistan Remote + Accepts Pakistan Global • Zero Duplicates</p>
                </div>

                <div style="margin-bottom:24px;">
                    {artifacts_banner}
                    {job_cards_html}
                </div>

                <div style="text-align:center; padding:18px; color:#64748b; font-size:12px; border-top:1px solid #1e293b;">
                    Curated automatically for {html.escape(settings.CANDIDATE_NAME)} • Every job is numbered 01–{len(jobs):02d} to match its attached CV &amp; Cover Letter PDFs.
                </div>
            </div>
        </body>
        </html>
        """
