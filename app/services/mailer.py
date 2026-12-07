from __future__ import annotations

import smtplib
from email.message import EmailMessage


class MailError(RuntimeError):
    pass


def send_email(settings: dict, subject: str, body: str) -> None:
    host = (settings.get("smtp_host") or "").strip()
    recipient = (settings.get("alert_email") or "").strip()
    if not host or not recipient:
        raise MailError("Set an SMTP host and an alert email address in Settings.")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.get("smtp_from") or "kete@localhost"
    message["To"] = recipient
    message.set_content(body)
    port = int(settings.get("smtp_port") or 1025)
    try:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.ehlo()
            if settings.get("smtp_starttls"):
                smtp.starttls()
                smtp.ehlo()
            username = (settings.get("smtp_username") or "").strip()
            password = settings.get("smtp_password") or ""
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    except OSError as exc:
        raise MailError(str(exc)) from exc


def new_matches_email(search_name: str, rows: list[dict], language: str = "en") -> tuple[str, str]:
    if language == "zh-Hant":
        subject = f"Kete：{search_name} 有 {len(rows)} 筆新刊登"
        lines = [f"「{search_name}」有 {len(rows)} 筆新的符合刊登。", ""]
    else:
        subject = f"Kete: {len(rows)} new rental(s) for {search_name}"
        lines = [f"{len(rows)} new match(es) for “{search_name}”.", ""]
    for row in rows:
        rent = row.get("rent_weekly")
        rent_text = "rent n/a" if rent is None else f"${rent:g}/week"
        beds = row.get("bedrooms")
        bed_text = "?" if beds is None else str(beds)
        sources = ", ".join(row.get("sources") or [])
        lines.append(f"- {row.get('address')} · {rent_text} · {bed_text} bed · {sources}")
        if row.get("discrepancy"):
            lines.append(f"  discrepancy: {row['discrepancy']}")
    lines.append("")
    lines.append("Open Kete to compare them. Favourites keep a snapshot if a listing disappears.")
    return subject, "\n".join(lines)


def budget_email(kind: str, spend: float, cap: float, language: str = "en") -> tuple[str, str]:
    if kind == "warn":
        subject = "Kete: AI budget is nearly used"
        body = (
            f"AI spend this month is ${spend:.4f} of a ${cap:.2f} cap. "
            "Stage 2 (subjective checks) will pause when the cap is reached. "
            "Hard filters keep running."
        )
    else:
        subject = "Kete: AI stage 2 is paused"
        body = (
            f"AI spend this month reached ${spend:.4f}, at or over the ${cap:.2f} cap. "
            "Subjective checks are paused until next month or until you raise the cap. "
            "Hard filters and alerts still run."
        )
    if language == "zh-Hant":
        if kind == "warn":
            subject = "Kete：本月 AI 預算快用完了"
            body = f"本月 AI 花費 ${spend:.4f}，上限 ${cap:.2f}。到達上限後會暫停主觀條件判斷，硬性條件仍會篩選。"
        else:
            subject = "Kete：已暫停 AI 第二層篩選"
            body = f"本月 AI 花費 ${spend:.4f}，已達上限 ${cap:.2f}。主觀條件暫停，硬性條件與新刊登通知仍會運作。"
    return subject, body
