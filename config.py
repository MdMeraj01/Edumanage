import os
from urllib.parse import quote_plus
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _database_uri():
    url = (os.getenv("DATABASE_URL") or "").strip()
    if url:
        # Normalize postgres:// or postgresql:// to postgresql+psycopg2:// for SQLAlchemy 2.x
        if url.startswith("postgres://"):
            return "postgresql+psycopg2://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg2://" + url[len("postgresql://"):]
        return url
    user = os.getenv("DB_USER", "postgres")
    pwd = quote_plus(os.getenv("DB_PASSWORD", ""))
    host = os.getenv("DB_HOST", "localhost")
    port = os.getenv("DB_PORT", "5432")
    name = os.getenv("DB_NAME", "edumanage")
    return f"postgresql+psycopg2://{user}:{pwd}@{host}:{port}/{name}"


class BaseConfig:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = (
        {"pool_pre_ping": True, "pool_recycle": 240}
        if SQLALCHEMY_DATABASE_URI.startswith("sqlite")
        else {
            "pool_pre_ping": True,
            "pool_recycle": 240,
            "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "5")),
            "pool_timeout": 15,
            "connect_args": {"connect_timeout": 10},
        }
    )

    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    GENERATED_FOLDER = os.path.join(BASE_DIR, "generated")
    BACKUP_FOLDER = os.path.join(BASE_DIR, "backups")
    MAX_CONTENT_LENGTH = 32 * 1024 * 1024  # 32 MB (allows up to 30 compressed gallery photos per batch)

    # Cloudinary image storage (optional — falls back cleanly to local disk + DB backup when unset)
    CLOUDINARY_URL = os.getenv("CLOUDINARY_URL", "")
    CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
    CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")
    CLOUDINARY_FOLDER = os.getenv("CLOUDINARY_FOLDER", "edumanage")
    CLOUDINARY_ENABLED = os.getenv("CLOUDINARY_ENABLED", "1") == "1"

    # Address printed inside the QR codes of ID cards and certificates (e.g. https://school.example.com).
    # Leave empty to use the address the admin is browsing from.
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "")

    # Email (optional). Leave MAIL_SERVER empty and the app simply does not offer to send email.
    MAIL_SERVER = os.getenv("MAIL_SERVER", "")
    MAIL_PORT = int(os.getenv("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "1") == "1"
    MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "0") == "1"
    MAIL_USERNAME = os.getenv("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER", "") or os.getenv("MAIL_USERNAME", "") or None

    # Push notifications (phones and computers). Leave the keys empty and the app creates them once and keeps them in
    # generated/vapid_keys.json. Keep that file safe: if the keys change, every phone must turn notifications on again.
    VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
    VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
    VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "")         # e.g. mailto:office@yourinstitute.com
    PUSH_DISABLED = os.getenv("PUSH_DISABLED", "0") == "1"
    PUSH_SYNC = os.getenv("PUSH_SYNC", "0") == "1"

    # ---- AI (Google Gemini). Leave GEMINI_API_KEY empty and every AI button simply stays hidden. ----
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    # "gemini-flash-latest" always points at Google's current Flash model, so the app keeps working when a model is retired.
    # To pin one model, write e.g. GEMINI_MODEL=gemini-3.6-flash in .env.
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest")   # tried once if the main model is unavailable or retired
    AI_ENABLED = os.getenv("AI_ENABLED", "1") == "1"                                 # 0 = switch all AI off
    AI_TIMEOUT_SECONDS = int(os.getenv("AI_TIMEOUT_SECONDS", "40"))
    # Privacy: by default student names are NOT sent to Gemini in the "Ask AI" assistant (student IDs are sent instead).
    AI_SEND_STUDENT_NAMES = os.getenv("AI_SEND_STUDENT_NAMES", "0") == "1"
    AI_USER_LIMIT = os.getenv("AI_USER_LIMIT", "60 per hour")            # per signed-in person
    AI_PUBLIC_CHAT_LIMIT = os.getenv("AI_PUBLIC_CHAT_LIMIT", "20 per hour;100 per day")   # per visitor address (website chat)
    AI_MAX_CONCURRENT = int(os.getenv("AI_MAX_CONCURRENT", "12"))        # simultaneous upstream Gemini calls per worker
    AI_QUEUE_TIMEOUT_SECONDS = float(os.getenv("AI_QUEUE_TIMEOUT_SECONDS", "12"))
    AI_RETRY_ATTEMPTS = int(os.getenv("AI_RETRY_ATTEMPTS", "2"))         # exponential backoff retries on 429/5xx
    AI_RETRY_BASE_DELAY = float(os.getenv("AI_RETRY_BASE_DELAY", "0.45"))
    AI_CACHE_TTL_SECONDS = int(os.getenv("AI_CACHE_TTL_SECONDS", "45"))
    AI_POOL_SIZE = int(os.getenv("AI_POOL_SIZE", "32"))

    # Country code put in front of 10-digit phone numbers for WhatsApp links (91 = India)
    DEFAULT_COUNTRY_CODE = os.getenv("DEFAULT_COUNTRY_CODE", "91")

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 8  # 8 hours
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = 60 * 60 * 24 * 14  # 14 days
    WTF_CSRF_TIME_LIMIT = 60 * 60 * 8

    # Login security
    MAX_FAILED_LOGINS = 5
    LOCKOUT_MINUTES = 15
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")

    # Attendance rules (minutes / metres). Change here if the institute's policy changes.
    ATTENDANCE_RULES = {
        "teacher_checkin_opens_min": 15,   # teacher can start the lecture this long before it begins
        "ontime_grace_min": 5,             # arriving up to this long after start still counts on time
        "student_checkin_opens_min": 10,   # students can check in this long before the lecture
        "edit_window_min": 60,             # teacher may change attendance until this long after the lecture ends
        "max_accuracy_m": 100,             # reject GPS readings less accurate than this
        "default_radius_m": 100,           # allowed distance from the branch point
    }

    # Shown times are UTC + this offset (330 = India, IST)
    DISPLAY_UTC_OFFSET_MINUTES = int(os.getenv("DISPLAY_UTC_OFFSET_MINUTES", "330"))


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    SEND_FILE_MAX_AGE_DEFAULT = 0


class ProductionConfig(BaseConfig):
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    SEND_FILE_MAX_AGE_DEFAULT = 60 * 60 * 24 * 7  # 7 days cache for static assets


class TestingConfig(BaseConfig):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    SECRET_KEY = "test"
    MAIL_SERVER = "localhost"          # Flask-Mail does not really send while TESTING
    PUSH_SYNC = True                   # send pushes right away instead of on a background thread
    PUSH_FAKE = True                   # tests replace the real delivery function
    GEMINI_API_KEY = "test-key"        # tests replace the real Gemini call
    GEMINI_MODEL = "gemini-flash-latest"
    GEMINI_FALLBACK_MODEL = "gemini-flash-lite-latest"
    AI_ENABLED = True
    AI_RETRY_ATTEMPTS = 0
    AI_RETRY_BASE_DELAY = 0.0
    AI_CACHE_TTL_SECONDS = 0
    VAPID_PUBLIC_KEY = ""
    VAPID_PRIVATE_KEY = ""
    CLOUDINARY_ENABLED = False


config = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}
