from datetime import datetime
from extensions import db
from .mixins import TimestampMixin

ENQUIRY_STATUSES = [("new", "New"), ("contacted", "Contacted"), ("visit", "Visit / demo planned"),
                    ("converted", "Admitted"), ("lost", "Lost")]
OPEN_ENQUIRY = ("new", "contacted", "visit")
ENQUIRY_SOURCES = [("walk_in", "Walk-in"), ("phone", "Phone call"), ("website", "Website"), ("referral", "Referral"),
                   ("social", "Social media"), ("poster", "Poster / pamphlet"), ("other", "Other")]
CONTACT_MODES = [("call", "Phone call"), ("whatsapp", "WhatsApp"), ("visit", "Visit"), ("other", "Other")]

NOTICE_AUDIENCES = [("all", "Everyone (staff, teachers, students, parents)"), ("teachers", "Teachers only"),
                    ("students_parents", "Students and parents")]
MESSAGE_AUDIENCES = [("batch", "Students and parents of one batch"), ("students", "All students (optionally one class)"),
                     ("dues", "Students with overdue fees"), ("teachers", "All teachers")]


class Enquiry(TimestampMixin, db.Model):
    """A person asking about admission, before any application exists."""
    __tablename__ = "enquiries"
    __table_args__ = (db.Index("ix_enquiry_branch_status_followup", "branch_id", "status", "next_follow_up"),)

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    student_name = db.Column(db.String(120), nullable=False)
    guardian_name = db.Column(db.String(120))
    phone = db.Column(db.String(20), nullable=False)
    phone_key = db.Column(db.String(15), nullable=False, index=True)       # last 10 digits, to spot repeats
    email = db.Column(db.String(120))
    class_interest = db.Column(db.String(80))
    source = db.Column(db.String(15), default="walk_in", nullable=False, index=True)
    status = db.Column(db.String(10), default="new", nullable=False, index=True)
    next_follow_up = db.Column(db.Date, index=True)
    notes = db.Column(db.Text)
    lost_reason = db.Column(db.String(200))
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))           # NULL = came from the public website form
    closed_at = db.Column(db.DateTime)

    branch = db.relationship("Branch", lazy="joined")
    admission = db.relationship("Admission", lazy="joined")
    followups = db.relationship("EnquiryNote", back_populates="enquiry", cascade="all, delete-orphan",
                                order_by="EnquiryNote.created_at.desc(), EnquiryNote.id.desc()")

    @property
    def reference(self):
        return f"ENQ-{self.id:05d}"

    @property
    def is_open(self):
        return self.status in OPEN_ENQUIRY

    @property
    def status_label(self):
        return dict(ENQUIRY_STATUSES).get(self.status, self.status)

    @property
    def source_label(self):
        return dict(ENQUIRY_SOURCES).get(self.source, self.source)


class EnquiryNote(db.Model):
    """One contact attempt or remark in an enquiry's history."""
    __tablename__ = "enquiry_notes"

    id = db.Column(db.Integer, primary_key=True)
    enquiry_id = db.Column(db.Integer, db.ForeignKey("enquiries.id"), nullable=False, index=True)
    mode = db.Column(db.String(10), default="call", nullable=False)
    note = db.Column(db.Text, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    enquiry = db.relationship("Enquiry", back_populates="followups")
    author = db.relationship("User", lazy="joined")

    @property
    def mode_label(self):
        return dict(CONTACT_MODES).get(self.mode, self.mode)


class Notice(TimestampMixin, db.Model):
    """Announcement shown on the Notices page of its audience. branch_id NULL = every branch (owner only)."""
    __tablename__ = "notices"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), index=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("batches.id"), index=True)   # only with students_parents
    title = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(16), default="all", nullable=False)
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    expires_on = db.Column(db.Date)
    attachment = db.Column(db.String(80))
    attachment_name = db.Column(db.String(150))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))

    branch = db.relationship("Branch", lazy="joined")
    batch = db.relationship("Batch", lazy="joined")
    author = db.relationship("User", lazy="joined")

    @property
    def audience_label(self):
        return {"all": "Everyone", "teachers": "Teachers", "students_parents": "Students and parents"}.get(
            self.audience, self.audience)


class Notification(db.Model):
    """Something for one user's bell. `link` is a path inside this site."""
    __tablename__ = "notifications"
    __table_args__ = (db.Index("ix_notification_user_unread", "user_id", "is_read"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    kind = db.Column(db.String(15), default="system", nullable=False)
    title = db.Column(db.String(150), nullable=False)
    body = db.Column(db.String(300))
    link = db.Column(db.String(200))
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    read_at = db.Column(db.DateTime)


class Message(TimestampMixin, db.Model):
    """A message sent to a group (log of the Communication page)."""
    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    subject = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience_kind = db.Column(db.String(10), nullable=False)
    audience_label = db.Column(db.String(150), nullable=False)
    send_email = db.Column(db.Boolean, default=False, nullable=False)
    recipient_count = db.Column(db.Integer, default=0, nullable=False)
    in_app_count = db.Column(db.Integer, default=0, nullable=False)
    email_sent = db.Column(db.Integer, default=0, nullable=False)
    email_failed = db.Column(db.Integer, default=0, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))

    branch = db.relationship("Branch", lazy="joined")
    author = db.relationship("User", lazy="joined")
    recipients = db.relationship("MessageRecipient", back_populates="message", cascade="all, delete-orphan",
                                 order_by="MessageRecipient.name")


class MessageRecipient(db.Model):
    """One person who got a message, with their own personalised text (used for the WhatsApp sheet too)."""
    __tablename__ = "message_recipients"

    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.Integer, db.ForeignKey("messages.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"))
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20))
    email = db.Column(db.String(120))
    body = db.Column(db.Text, nullable=False)
    in_app = db.Column(db.Boolean, default=False, nullable=False)
    email_status = db.Column(db.String(8), default="none", nullable=False)   # none | sent | failed

    message = db.relationship("Message", back_populates="recipients")
