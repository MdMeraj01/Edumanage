from datetime import datetime
from extensions import db
from .mixins import TimestampMixin


class PushSubscription(TimestampMixin, db.Model):
    """One phone / browser that agreed to get push notifications. The endpoint is the address of that device's push service."""
    __tablename__ = "push_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    endpoint_hash = db.Column(db.String(64), unique=True, nullable=False)     # sha256 of the endpoint (unique key)
    endpoint = db.Column(db.Text, nullable=False)
    p256dh = db.Column(db.String(200), nullable=False)
    auth = db.Column(db.String(100), nullable=False)
    device = db.Column(db.String(80))                                          # e.g. "Chrome on Android"
    failures = db.Column(db.Integer, default=0, nullable=False)
    last_used_at = db.Column(db.DateTime)
    last_error = db.Column(db.String(200))

    user = db.relationship("User", lazy="joined")


class ReminderSent(db.Model):
    """Remembers which automatic reminders were already sent, so running the reminder job twice never repeats them."""
    __tablename__ = "reminders_sent"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
