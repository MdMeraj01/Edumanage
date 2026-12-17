import io
import os
import uuid
from flask import current_app
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


def _ensure_upload_table():
    """Auto-create uploaded_files if missing on existing databases (e.g. Render without manual migrate)."""
    from extensions import db
    from app.models.uploaded_file import UploadedFile
    UploadedFile.__table__.create(bind=db.engine, checkfirst=True)


def _store_upload_blob(folder, filename, raw):
    try:
        from extensions import db
        from app.models.uploaded_file import UploadedFile
        _ensure_upload_table()
        db.session.merge(UploadedFile(folder=folder, filename=os.path.basename(filename), data=raw))
    except Exception:
        current_app.logger.debug("Could not persist upload %s/%s in DB", folder, filename, exc_info=True)


def _delete_upload_blob(folder, filename):
    try:
        from extensions import db
        from app.models.uploaded_file import UploadedFile
        _ensure_upload_table()
        db.session.query(UploadedFile).filter_by(folder=folder, filename=os.path.basename(filename)).delete()
    except Exception:
        current_app.logger.debug("Could not delete upload %s/%s from DB", folder, filename, exc_info=True)


def resolve_upload_path(folder, filename):
    """Return local path for an uploaded file, restoring from DB backup if ephemeral disk was wiped."""
    if not filename:
        return None
    safe = os.path.basename(filename)
    target_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], folder)
    path = os.path.join(target_dir, safe)
    if os.path.exists(path):
        return path
    try:
        from extensions import db
        from app.models.uploaded_file import UploadedFile
        _ensure_upload_table()
        row = db.session.get(UploadedFile, (folder, safe))
        if row and row.data:
            os.makedirs(target_dir, exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(row.data)
            return path
    except Exception:
        current_app.logger.debug("Could not restore upload %s/%s from DB", folder, safe, exc_info=True)
    return None


def save_image(file_storage, folder, max_px=600, max_bytes=2 * 1024 * 1024):
    """Validate (really an image), shrink and store. Returns the new filename.
    Raises ValueError with a user-friendly message."""
    name = (file_storage.filename or "").lower()
    if "." not in name or name.rsplit(".", 1)[1] not in IMAGE_EXTENSIONS:
        raise ValueError("Upload a PNG, JPG or WEBP image.")
    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if size > max_bytes:
        raise ValueError(f"Image is too large. Maximum size is {max_bytes // (1024 * 1024)} MB.")
    try:
        img = Image.open(file_storage.stream)
        img.verify()
        file_storage.stream.seek(0)
        img = ImageOps.exif_transpose(Image.open(file_storage.stream))
    except Exception:
        raise ValueError("This file is not a valid image.")

    img.thumbnail((max_px, max_px))
    has_alpha = img.mode in ("RGBA", "LA", "P")
    target_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], folder)
    os.makedirs(target_dir, exist_ok=True)
    if has_alpha:
        filename, fmt, img = f"{uuid.uuid4().hex}.png", "PNG", img.convert("RGBA")
    else:
        filename, fmt, img = f"{uuid.uuid4().hex}.jpg", "JPEG", img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, fmt)
    raw = buf.getvalue()
    with open(os.path.join(target_dir, filename), "wb") as fh:
        fh.write(raw)
    _store_upload_blob(folder, filename, raw)
    return filename


def delete_upload(folder, filename):
    if not filename:
        return
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], folder, os.path.basename(filename))
    try:
        os.remove(path)
    except OSError:
        pass
    _delete_upload_blob(folder, filename)


DOC_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp"}


def save_document(file_storage, folder="documents", max_bytes=5 * 1024 * 1024):
    """Store a PDF/image exactly as uploaded (after checking it really is one).
    Returns (stored_name, original_name, size). Raises ValueError."""
    from werkzeug.utils import secure_filename
    original = secure_filename(file_storage.filename or "") or "document"
    ext = original.rsplit(".", 1)[1].lower() if "." in original else ""
    if ext not in DOC_EXTENSIONS:
        raise ValueError("Upload a PDF, PNG, JPG or WEBP file.")
    data = file_storage.read()
    if len(data) > max_bytes:
        raise ValueError(f"File is too large. Maximum size is {max_bytes // (1024 * 1024)} MB.")
    if not data:
        raise ValueError("The file is empty.")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("This file is not a valid PDF.")
    else:
        import io
        try:
            Image.open(io.BytesIO(data)).verify()
        except Exception:
            raise ValueError("This file is not a valid image.")
    target_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], folder)
    os.makedirs(target_dir, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(target_dir, stored), "wb") as fh:
        fh.write(data)
    return stored, original, len(data)


ATTACHMENT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt"}
INLINE_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp"}          # the browser may show these; the rest download


def save_attachment(file_storage, folder, max_bytes=10 * 1024 * 1024):
    """Store a teaching file (PDF, image, Word, PowerPoint, Excel, text) after checking its content really matches
    its extension. Returns (stored_name, original_name, size). Raises ValueError with a friendly message."""
    from werkzeug.utils import secure_filename
    original = secure_filename(file_storage.filename or "") or "file"
    ext = original.rsplit(".", 1)[1].lower() if "." in original else ""
    if ext not in ATTACHMENT_EXTENSIONS:
        raise ValueError("Upload a PDF, image, Word, PowerPoint, Excel or text file.")
    data = file_storage.read()
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"File is too large. Maximum size is {max_bytes // (1024 * 1024)} MB.")
    if ext == "pdf":
        ok = data.startswith(b"%PDF-")
    elif ext in ("docx", "pptx", "xlsx"):
        ok = data.startswith(b"PK\x03\x04")                       # Office Open XML files are zip archives
    elif ext in ("doc", "ppt", "xls"):
        ok = data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    elif ext == "txt":
        try:
            data.decode("utf-8")
            ok = b"\x00" not in data
        except UnicodeDecodeError:
            ok = False
    else:
        import io
        try:
            Image.open(io.BytesIO(data)).verify()
            ok = True
        except Exception:
            ok = False
    if not ok:
        raise ValueError(f"This file does not look like a real .{ext} file.")
    target_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], folder)
    os.makedirs(target_dir, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(target_dir, stored), "wb") as fh:
        fh.write(data)
    return stored, original, len(data)


def send_private(folder, filename, download_name=None, as_attachment=False, no_cache=None):
    """Serve a private upload. Caller MUST have checked permission + branch first."""
    from flask import request, send_from_directory
    resolve_upload_path(folder, filename)
    ext = os.path.basename(filename).rsplit(".", 1)[-1].lower()
    force_dl = as_attachment or request.args.get("download") == "1"
    resp = send_from_directory(os.path.join(current_app.config["UPLOAD_FOLDER"], folder),
                               os.path.basename(filename), download_name=download_name,
                               as_attachment=force_dl or ext not in INLINE_EXTENSIONS)
    if no_cache is None:
        no_cache = not bool(request.args.get("v"))
    if no_cache:
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    else:
        resp.cache_control.public = False
        resp.cache_control.private = True
        resp.cache_control.max_age = 3600
    return resp


def pdf_attachment_response(data, filename):
    """Return a PDF inline for preview, or as attachment when `?download=1` is passed."""
    from flask import Response, request
    safe_name = os.path.basename(filename or "document.pdf").replace('"', "")
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    return Response(
        data,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'{disp}; filename="{safe_name}"',
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "Vary": "Cookie",
        },
    )
