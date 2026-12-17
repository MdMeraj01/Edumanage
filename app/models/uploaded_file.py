from datetime import datetime
from extensions import db


class UploadedFile(db.Model):
    """DB fallback copy of uploaded images (student/staff photos, institute logo) so files survive ephemeral restarts."""
    __tablename__ = "uploaded_files"

    folder = db.Column(db.String(40), primary_key=True)
    filename = db.Column(db.String(255), primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
