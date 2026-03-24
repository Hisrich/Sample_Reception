import logging
import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime

logger = logging.getLogger(__name__)


# Internal helpers


def _get_config():
    """
    Import inside the function so this module can be imported before the
    Flask application context is fully initialised.
    """
    from models import EmailConfig
    return EmailConfig.query.first()


def _parse_recipients(raw: str) -> list:
    """Return a clean list of email addresses from a comma/semicolon string."""
    if not raw:
        return []
    return [addr.strip() for addr in raw.replace(";", ",").split(",") if addr.strip()]


def _open_smtp(config):
    """Open and authenticate an SMTP connection from the stored config."""
    if config.use_tls:
        conn = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=15)
        conn.ehlo()
        conn.starttls()
        conn.ehlo()
    else:
        # Port 465 — implicit SSL
        conn = smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=15)
        conn.ehlo()

    if config.smtp_user and config.smtp_pass:
        conn.login(config.smtp_user, config.smtp_pass)

    return conn


def _dispatch(config, to_addresses, subject, html_body, text_body):
    """
    Build a MIME message and send it.  Called from a background thread —
    all exceptions are caught and logged.
    """
    if not to_addresses:
        logger.warning("email_service: no recipients supplied, message not sent.")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = config.from_email
    msg["To"]      = ", ".join(to_addresses)

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html",  "utf-8"))

    try:
        conn = _open_smtp(config)
        conn.sendmail(config.from_email, to_addresses, msg.as_string())
        conn.quit()
        logger.info("email_service: sent '%s' to %s", subject, to_addresses)
    except Exception as exc:
        logger.error("email_service: failed to send '%s' to %s — %s",
                     subject, to_addresses, exc)
        raise  # re-raise so send_test_email can surface the error


# ─────────────────────────────────────────────────────────────────────────────
# Email templates
# ─────────────────────────────────────────────────────────────────────────────

_GREEN  = "#00875A"
_GREEN2 = "#006644"
_LIGHT  = "#EAF7F2"
_MUTED  = "#6B7280"
_BORDER = "#D1FAE5"


def _html_wrapper(title, body_html, from_email):
    """Wrap an inner HTML snippet in the branded email shell."""
    year = datetime.now().year
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1.0">
  <title>{title}</title>
</head>
<body style="margin:0;padding:0;background:#F3F4F6;
             font-family:Arial,Helvetica,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0"
         style="background:#F3F4F6;padding:32px 16px;">
    <tr>
      <td align="center">
        <table width="600" cellpadding="0" cellspacing="0"
               style="background:#ffffff;border-radius:10px;overflow:hidden;
                      border:1px solid {_BORDER};max-width:600px;width:100%;">

          <!-- Header -->
          <tr>
            <td style="background:{_GREEN};padding:22px 32px;">
              <span style="color:#ffffff;font-size:20px;font-weight:700;
                           letter-spacing:.5px;">NFSL Laboratory</span><br>
              <span style="color:#A7F3D0;font-size:13px;margin-left:12px;">
                Sample Reception System
              </span>
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding:28px 32px 20px;">
              {body_html}
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="background:{_LIGHT};padding:16px 32px;
                       border-top:1px solid {_BORDER};">
              <p style="margin:0;font-size:11px;color:{_MUTED};line-height:1.6;">
                This is an automated notification from the NFSL Sample Reception
                System.<br>Sent from: {from_email} <br>&nbsp;&middot;&nbsp;&copy; {year} NFSL
              </p>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _row(label, value):
    """Single detail row inside a sample info table."""
    if not value:
        return ""
    return f"""
    <tr>
      <td style="padding:7px 12px;font-size:12px;color:{_MUTED};font-weight:600;
                 width:38%;border-bottom:1px solid {_BORDER};
                 background:{_LIGHT};">{label}</td>
      <td style="padding:7px 12px;font-size:13px;color:#111827;
                 border-bottom:1px solid {_BORDER};">{value}</td>
    </tr>"""


def _build_sample_notification(sample, config):
    """
    Build and return (subject, html_body, text_body) for a new-sample
    registration notification.
    """
    subject = f"Sample Received \u2014 {sample.lab_id}"

    def _fmt(dt):
        if not dt:
            return "\u2014"
        return dt.strftime("%d %b %Y, %H:%M") if hasattr(dt, "strftime") else str(dt)

    tests      = sample.test_request    or "\u2014"
    section    = sample.section_assigned or "\u2014"
    origin     = sample.origin          or "\u2014"
    descriptor = sample.sample_descriptor or "\u2014"
    reason_val = sample.reason          or "\u2014"
    remarks    = sample.remarks         or ""

    location_parts = [p for p in [sample.town, sample.region, sample.country] if p]
    location = ", ".join(location_parts) if location_parts else "\u2014"

    # Extra rows that depend on descriptor type
    extra_rows = ""
    if sample.sample_descriptor == "Specimen":
        if sample.species:
            extra_rows += _row("Species", sample.species)
        if sample.clinical_history:
            extra_rows += _row("Clinical History", sample.clinical_history)
    elif sample.sample_descriptor == "Product":
        if sample.product_name:
            extra_rows += _row("Product Name", sample.product_name)
        if sample.brand_name:
            extra_rows += _row("Brand / Trade Name", sample.brand_name)

    remarks_block = ""
    if remarks:
        remarks_block = f"""
        <p style="margin:14px 0 0;padding:10px 14px;font-size:12px;
                  color:{_MUTED};background:{_LIGHT};border-radius:6px;
                  border-left:3px solid {_GREEN};">
          <strong>Remarks:</strong> {remarks}
        </p>"""

    inner_html = f"""
      <h2 style="margin:0 0 6px;font-size:18px;color:#111827;">
        New Sample Registered
      </h2>
      <p style="margin:0 0 20px;font-size:13px;color:{_MUTED};">
        A sample has been registered and is awaiting processing.
      </p>

      <!-- SN / Lab ID badges -->
      <table cellpadding="0" cellspacing="0" style="margin-bottom:20px;">
        <tr>
          <td style="background:{_GREEN};color:#fff;font-size:13px;font-weight:700;
                     padding:6px 16px;border-radius:20px;letter-spacing:.4px;">
            {sample.sn}
          </td>
          <td width="10"></td>
          <td style="background:{_LIGHT};color:{_GREEN2};font-size:13px;
                     font-weight:700;padding:6px 16px;border-radius:20px;
                     border:1px solid {_BORDER};letter-spacing:.4px;">
            {sample.lab_id}
          </td>
        </tr>
      </table>

      <!-- Detail table -->
      <table cellpadding="0" cellspacing="0" width="100%"
             style="border:1px solid {_BORDER};border-radius:8px;overflow:hidden;
                    border-collapse:collapse;margin-bottom:4px;">
        {_row("Sample ID",      sample.sample_id)}
        {_row("Sample Type",    sample.sample_type)}
        {_row("No. of Samples", str(sample.num_samples))}
        {_row("Sample Description",     descriptor)}
        {_row("Origin",         origin)}
        {_row("Sender's Name",         sample.sender_name)}
        {_row("Owner's Name",          sample.owner_name or "\u2014")}
        {_row("Location",       location)}
        {_row("Date Received",  _fmt(sample.date_received))}
        {_row("Received By",    sample.received_by_initials or "\u2014")}
        {_row("Tests Requested", tests)}
        {_row("Section",        section)}
        {_row("Reason",         reason_val)}
        {extra_rows}
      </table>
      {remarks_block}

      <p style="margin:20px 0 0;font-size:12px;color:{_MUTED};">
        Log in to the NFSL Sample Reception System to view the full record.
      </p>
    """

    html_body = _html_wrapper(subject, inner_html, config.from_email)

    # Plain-text fallback
    text_body = (
        f"NFSL \u2014 New Sample Registered\n"
        f"{'=' * 44}\n\n"
        f"Serial No.  : {sample.sn}\n"
        f"Lab ID      : {sample.lab_id}\n"
        f"Sample ID   : {sample.sample_id}\n"
        f"Type        : {sample.sample_type}\n"
        f"No. Samples : {sample.num_samples}\n"
        f"Descriptor  : {descriptor}\n"
        f"Origin      : {origin}\n"
        f"Sender      : {sample.sender_name}\n"
        f"Owner       : {sample.owner_name or chr(8212)}\n"
        f"Location    : {location}\n"
        f"Date Recv'd : {_fmt(sample.date_received)}\n"
        f"Received By : {sample.received_by_initials or chr(8212)}\n"
        f"Tests       : {tests}\n"
        f"Section     : {section}\n"
        f"Reason      : {reason_val}\n"
        + (f"Remarks     : {remarks}\n" if remarks else "")
        + "\nLog in to the NFSL system to view the full record.\n"
    )

    return subject, html_body, text_body


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def send_sample_notification(sample, app=None):
    """
    Dispatch a new-sample notification to all addresses in
    EmailConfig.notification_emails on a background thread.

    Parameters
    ----------
    sample : SampleReception
        The committed sample record.
    app : Flask application instance, optional
        Required when calling from outside a request context (e.g. bulk upload)
        so the background thread can push its own app context for DB access.
    """
    def _run():
        ctx = app.app_context() if app else None
        if ctx:
            ctx.push()
        try:
            config = _get_config()
            if not config or not config.smtp_host:
                logger.info("email_service: SMTP not configured — skipping notification.")
                return

            recipients = _parse_recipients(
                getattr(config, "notification_emails", "") or ""
            )
            if not recipients:
                logger.info("email_service: No notification_emails set — skipping.")
                return

            subject, html_body, text_body = _build_sample_notification(sample, config)
            _dispatch(config, recipients, subject, html_body, text_body)

        except Exception as exc:
            logger.error("email_service: send_sample_notification crashed: %s", exc)
        finally:
            if ctx:
                ctx.pop()

    threading.Thread(target=_run, daemon=True).start()


def send_test_email(to_address, app=None):
    config = _get_config()

    if not config or not config.smtp_host:
        return {"ok": False, "error": "SMTP is not configured yet. Save settings first."}
    if not to_address:
        return {"ok": False, "error": "Please enter a recipient address."}

    # ← Fix: parse the comma-separated string into a proper list
    recipients = _parse_recipients(to_address)
    if not recipients:
        return {"ok": False, "error": "No valid recipient addresses found."}

    subject = "NFSL - Sample Reception \u2014 Email Configuration Test"

    inner_html = f"""
      <h2 style="margin:0 0 8px;font-size:18px;color:#111827;">
        Test Email
      </h2>
      <p style="font-size:14px;color:#374151;margin:0 0 20px;">
        Your NFSL email configuration is working correctly.
        Notification emails will be sent to the addresses listed in
        <strong>Notification Recipients</strong> on the Email Config page.
      </p>
      <table cellpadding="0" cellspacing="0" width="100%"
             style="border:1px solid {_BORDER};border-radius:8px;overflow:hidden;
                    border-collapse:collapse;">
        {_row("SMTP Host",  config.smtp_host)}
        {_row("SMTP Port",  str(config.smtp_port))}
        {_row("Encryption", "TLS (STARTTLS)" if config.use_tls else "SSL")}
        {_row("From",       config.from_email)}
        {_row("Sent to",    ", ".join(recipients))}
        {_row("Timestamp",  datetime.now().strftime("%d %b %Y, %H:%M:%S"))}
      </table>
    """

    html_body = _html_wrapper(subject, inner_html, config.from_email)

    text_body = (
        "NFSL \u2014 Email Configuration Test\n"
        + "=" * 44 + "\n\n"
        "Your NFSL email configuration is working correctly.\n\n"
        f"SMTP Host : {config.smtp_host}\n"
        f"SMTP Port : {config.smtp_port}\n"
        f"Encryption: {'TLS' if config.use_tls else 'SSL'}\n"
        f"From      : {config.from_email}\n"
        f"Sent to   : {', '.join(recipients)}\n"
        f"Timestamp : {datetime.now().strftime('%d %b %Y, %H:%M:%S')}\n"
    )

    try:
        _dispatch(config, recipients, subject, html_body, text_body)  # ← recipients not [to_address]
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}