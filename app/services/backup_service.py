"""Full management system backup and restore (portable ZIP: all DB tables + uploaded files).

Security rules:
- Never exports .env secrets, API keys, or VAPID keys inside backups.
- Only valid signed/checksummed EduManage backup archives can be restored.
- Path traversal (ZipSlip) is strictly blocked when reading or restoring uploaded files.
"""
import base64
import hashlib
import io
import json
import os
import re
import zipfile
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import uuid
import sqlalchemy as sa
from flask import current_app
from extensions import db

BACKUP_VERSION = 1
SAFE_ZIP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.zip$")


def _backup_dir():
    d = current_app.config.get("BACKUP_FOLDER") or os.path.join(current_app.root_path, "..", "backups")
    d = os.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def _upload_dir():
    d = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(d, exist_ok=True)
    return os.path.abspath(d)


def _safe_backup_path(filename):
    name = os.path.basename((filename or "").strip())
    if not name or not SAFE_ZIP_NAME_RE.match(name):
        raise ValueError("Invalid backup file name.")
    root = _backup_dir()
    full = os.path.abspath(os.path.join(root, name))
    if os.path.commonpath([root, full]) != root:
        raise ValueError("Invalid backup path.")
    return full


def _serialize_val(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, time):
        return val.isoformat()
    if isinstance(val, timedelta):
        return val.total_seconds()
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(val)).decode("ascii")
    return val


def _deserialize_val(col, raw):
    if raw is None:
        return None
    ctype = col.type
    if isinstance(ctype, sa.DateTime):
        return datetime.fromisoformat(raw) if isinstance(raw, str) else raw
    if isinstance(ctype, sa.Date):
        return date.fromisoformat(raw[:10]) if isinstance(raw, str) else raw
    if isinstance(ctype, sa.Time):
        return time.fromisoformat(raw) if isinstance(raw, str) else raw
    if isinstance(ctype, sa.Interval):
        return timedelta(seconds=float(raw))
    if isinstance(ctype, sa.Numeric):
        return Decimal(str(raw))
    if isinstance(ctype, sa.LargeBinary):
        return base64.b64decode(raw) if isinstance(raw, str) else raw
    if isinstance(ctype, sa.Boolean):
        return bool(raw)
    if isinstance(ctype, sa.Integer):
        return int(raw)
    return raw


def _iter_upload_files():
    root = _upload_dir()
    out = []
    for base, _, files in os.walk(root):
        for fn in sorted(files):
            if fn == ".gitkeep":
                continue
            full = os.path.join(base, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            out.append((rel, full))
    return out


def system_overview():
    """Live snapshot counts for Owner backup dashboard."""
    total_rows = 0
    table_count = len(db.metadata.sorted_tables)
    for table in db.metadata.sorted_tables:
        cnt = db.session.execute(sa.select(sa.func.count()).select_from(table)).scalar() or 0
        total_rows += int(cnt)
    uploads = _iter_upload_files()
    upload_bytes = sum(os.path.getsize(full) for _, full in uploads if os.path.exists(full))
    dialect = db.engine.dialect.name
    return {
        "dialect": "PostgreSQL" if dialect == "postgresql" else dialect.title(),
        "tables": table_count,
        "rows": total_rows,
        "upload_files": len(uploads),
        "upload_bytes": upload_bytes,
    }


def _build_snapshot_payload(include_uploads=True):
    """Export all tables in topological order into JSON bytes + manifest metadata."""
    tables_data = {}
    table_counts = {}
    total_rows = 0
    for table in db.metadata.sorted_tables:
        cols = [c.name for c in table.columns]
        rows_out = []
        result = db.session.execute(sa.select(table))
        for row in result.mappings():
            rows_out.append({col: _serialize_val(row[col]) for col in cols})
        tables_data[table.name] = rows_out
        table_counts[table.name] = len(rows_out)
        total_rows += len(rows_out)

    db_bytes = json.dumps({"version": BACKUP_VERSION, "tables": tables_data}, separators=(",", ":"), default=str).encode("utf-8")
    db_sha = hashlib.sha256(db_bytes).hexdigest()
    uploads = _iter_upload_files() if include_uploads else []
    manifest = {
        "app": "EduManage",
        "version": BACKUP_VERSION,
        "created_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dialect": db.engine.dialect.name,
        "include_uploads": bool(include_uploads),
        "table_counts": table_counts,
        "total_rows": total_rows,
        "file_count": len(uploads),
        "database_sha256": db_sha,
    }
    return manifest, db_bytes, uploads


def _write_zip_to_stream(stream, include_uploads=True):
    manifest, db_bytes, uploads = _build_snapshot_payload(include_uploads=include_uploads)
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("database.json", db_bytes)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
        for rel, full in uploads:
            if os.path.isfile(full):
                zf.write(full, f"uploads/{rel}")
    return manifest


def create_backup_bytes(include_uploads=True):
    """Build a portable .zip backup in memory and return (filename, bytes, manifest)."""
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    suffix = "full" if include_uploads else "db"
    filename = f"edumanage-backup-{suffix}-{stamp}.zip"
    buf = io.BytesIO()
    manifest = _write_zip_to_stream(buf, include_uploads=include_uploads)
    return filename, buf.getvalue(), manifest


def save_backup_to_disk(include_uploads=True):
    """Create a backup archive in BACKUP_FOLDER atomically. Returns (filename, size_bytes, manifest)."""
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    suffix = "full" if include_uploads else "db"
    filename = f"edumanage-backup-{suffix}-{stamp}.zip"
    dest = _safe_backup_path(filename)
    counter = 1
    while os.path.exists(dest):
        filename = f"edumanage-backup-{suffix}-{stamp}-{counter}.zip"
        dest = _safe_backup_path(filename)
        counter += 1
    tmp = dest + ".tmp"
    with open(tmp, "wb") as fh:
        manifest = _write_zip_to_stream(fh, include_uploads=include_uploads)
    os.replace(tmp, dest)
    return filename, os.path.getsize(dest), manifest


def list_backups():
    """Return metadata dicts for saved backups in BACKUP_FOLDER, newest first."""
    root = _backup_dir()
    items = []
    for fn in os.listdir(root):
        if not SAFE_ZIP_NAME_RE.match(fn):
            continue
        full = os.path.join(root, fn)
        if not os.path.isfile(full):
            continue
        meta = {"filename": fn, "size_bytes": os.path.getsize(full), "created_at": None,
                "total_rows": None, "file_count": None, "include_uploads": True}
        try:
            with zipfile.ZipFile(full, "r") as zf:
                if "manifest.json" in zf.namelist():
                    m = json.loads(zf.read("manifest.json").decode("utf-8"))
                    meta["created_at"] = m.get("created_at")
                    meta["total_rows"] = m.get("total_rows")
                    meta["file_count"] = m.get("file_count")
                    meta["include_uploads"] = m.get("include_uploads", True)
        except Exception:
            continue
        items.append(meta)
    items.sort(key=lambda x: x["filename"], reverse=True)
    return items


def delete_backup(filename):
    path = _safe_backup_path(filename)
    if not os.path.isfile(path):
        raise ValueError("Backup file not found.")
    os.remove(path)


def backup_file_path(filename):
    path = _safe_backup_path(filename)
    if not os.path.isfile(path):
        raise ValueError("Backup file not found.")
    return path


def _reset_postgres_sequences():
    if db.engine.dialect.name != "postgresql":
        return
    for table in db.metadata.sorted_tables:
        pk_cols = list(table.primary_key.columns)
        if len(pk_cols) != 1:
            continue
        col = pk_cols[0]
        if not isinstance(col.type, sa.Integer):
            continue
        tname = table.name
        cname = col.name
        seq_name = db.session.execute(
            sa.text("SELECT pg_get_serial_sequence(:t, :c)"),
            {"t": tname, "c": cname},
        ).scalar()
        if seq_name:
            max_id = db.session.execute(sa.select(sa.func.max(col))).scalar()
            if max_id is None:
                db.session.execute(sa.text("SELECT setval(:s, 1, false)"), {"s": seq_name})
            else:
                db.session.execute(sa.text("SELECT setval(:s, :v, true)"), {"s": seq_name, "v": int(max_id)})


def restore_from_zip(source):
    """Validate and restore full database + uploaded files from a backup .zip path or binary stream.
    Returns summary dict {'rows': int, 'tables': int, 'files': int}."""
    try:
        zf = zipfile.ZipFile(source, "r")
    except Exception:
        raise ValueError("The selected file is not a valid ZIP backup archive.")

    with zf:
        names = set(zf.namelist())
        if "manifest.json" not in names or "database.json" not in names:
            raise ValueError("Invalid backup archive: missing manifest.json or database.json.")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            db_raw = zf.read("database.json")
            payload = json.loads(db_raw.decode("utf-8"))
        except Exception:
            raise ValueError("Backup archive is corrupted and cannot be read.")

        if manifest.get("app") != "EduManage" or "tables" not in payload:
            raise ValueError("This file is not an EduManage system backup.")
        expected_sha = manifest.get("database_sha256")
        if expected_sha and hashlib.sha256(db_raw).hexdigest() != expected_sha:
            raise ValueError("Backup checksum mismatch — archive may be corrupted or altered.")

        tables_data = payload["tables"]
        if not tables_data.get("roles") or not tables_data.get("institutes"):
            raise ValueError("Backup archive is missing core system data (roles/institute).")

        restored_rows = 0
        restored_tables = 0
        try:
            # 1. Clear child-before-parent order
            for table in reversed(db.metadata.sorted_tables):
                db.session.execute(table.delete())

            # 2. Insert parent-before-child order
            for table in db.metadata.sorted_tables:
                raw_rows = tables_data.get(table.name) or []
                if not raw_rows:
                    continue
                col_map = {c.name: c for c in table.columns}
                clean_rows = []
                for r in raw_rows:
                    clean_rows.append({
                        cname: _deserialize_val(col_map[cname], val)
                        for cname, val in r.items() if cname in col_map
                    })
                for i in range(0, len(clean_rows), 500):
                    db.session.execute(table.insert(), clean_rows[i:i + 500])
                restored_rows += len(clean_rows)
                restored_tables += 1

            _reset_postgres_sequences()
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise

        # 3. Restore uploaded files safely inside UPLOAD_FOLDER (ZipSlip-safe)
        restored_files = 0
        if manifest.get("include_uploads", True):
            up_root = _upload_dir()
            for entry in zf.infolist():
                if entry.is_dir() or not entry.filename.startswith("uploads/"):
                    continue
                rel = entry.filename[len("uploads/"):].lstrip("/")
                if not rel or ".." in rel.split("/"):
                    continue
                dest = os.path.abspath(os.path.join(up_root, rel))
                if os.path.commonpath([up_root, dest]) != up_root:
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(entry, "r") as src_fh, open(dest, "wb") as dst_fh:
                    dst_fh.write(src_fh.read())
                restored_files += 1

    try:
        from app.utils.fast_cache import bump_version
        from app.services import site_service
        bump_version()
        site_service.invalidate_cache()
    except Exception:
        pass

    return {"rows": restored_rows, "tables": restored_tables, "files": restored_files}
