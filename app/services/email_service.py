"""Optional email. Configure MAIL_SERVER (and the other MAIL_* settings in .env) to switch it on."""
from flask import current_app
from extensions import mail


def configured():
    return bool(current_app.config.get("MAIL_SERVER"))


def send_many(items):
    """items = [(to_address, subject, body)]. Returns a list of True / False, one per item. One bad address or a
    server hiccup only fails that one email."""
    from flask_mail import Message
    results = []
    if not items:
        return results
    with mail.connect() as conn:
        for to, subject, body in items:
            try:
                conn.send(Message(subject=subject, recipients=[to], body=body))
                results.append(True)
            except Exception:
                current_app.logger.exception("Email to %s failed", to)
                results.append(False)
    return results
