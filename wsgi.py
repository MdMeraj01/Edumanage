"""WSGI entry point for PythonAnywhere, Gunicorn, and Waitress."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dotenv import load_dotenv

load_dotenv(os.path.join(ROOT, ".env"))

from app import create_app  # noqa: E402

application = create_app(os.getenv("FLASK_ENV", "production"))
