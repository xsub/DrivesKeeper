"""Opt-in SMTP notifications. Configuration is local/admin-owned, never GUI input."""

from email.message import EmailMessage
import os
import smtplib
import ssl


def send_mail(config, device_id, report):
    if not config.get("enabled", False):
        return False
    if config.get("transport", "tls") not in ["tls", "starttls"]:
        raise ValueError("SMTP must use TLS or STARTTLS")
    recipients = config.get("to", [])
    if not isinstance(recipients, list) or not 1 <= len(recipients) <= 10:
        raise ValueError("SMTP requires 1..10 fixed recipients")
    message = EmailMessage()
    message["From"] = config["from"]
    message["To"] = ", ".join(recipients)
    message["Subject"] = "DrivesKeeper %s: %s" % (report["severity"], device_id)
    body = "\n".join(f["severity"] + ": " + f["message"] for f in report["findings"][:12])
    message.set_content(
        body[:12000] or "Previous findings are no longer observed; review the report."
    )
    context = ssl.create_default_context()
    if config.get("transport", "tls") == "tls":
        client = smtplib.SMTP_SSL(
            config["host"], config.get("port", 465), timeout=5, context=context
        )
    else:
        client = smtplib.SMTP(config["host"], config.get("port", 587), timeout=5)
    with client:
        if config.get("transport") == "starttls":
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
        if config.get("username"):
            password = os.environ.get(config.get("password_env", "DRIVESKEEPER_SMTP_PASSWORD"))
            if not password:
                raise ValueError("SMTP password environment variable unavailable")
            client.login(config["username"], password)
        client.send_message(message)
    return True
