import io
import json
import os
import zipfile
from datetime import date, time
from decimal import Decimal
from PIL import Image
from werkzeug.datastructures import FileStorage
from extensions import db
from app.models import Student, FeeDue, Institute, TimetableSlot
from app.utils import file_upload
from conftest import make_user, login, flashes
from test_batches import mk_batch, mk_teacher, mk_student, main_branch, admin


def _owner_client(client):
    make_user("owner", "backupboss")
    c = client.application.test_client()
    login(c, "backupboss")
    return c


def test_backup_download_save_delete_and_full_restore(client, app):
    main = main_branch()
    boss = _owner_client(client)

    # Create real records + uploaded .webp photo + decimal fee due
    s = mk_student(main, "Asha Original")
    img_buf = io.BytesIO()
    Image.new("RGB", (80, 80), (14, 124, 123)).save(img_buf, "PNG")
    img_buf.seek(0)
    s.photo = file_upload.save_image(FileStorage(img_buf, filename="asha.png"), "students")
    due = FeeDue(
        branch_id=main.id,
        student_id=s.id,
        session_id=s.session_id,
        kind="custom",
        period_key="bkp-1",
        label="Tuition Backup Test",
        due_date=date.today(),
        amount=Decimal("2500.50"),
        discount=Decimal("0.00"),
        paid=Decimal("0.00"),
        status="pending",
    )
    t = mk_teacher(main)
    batch = mk_batch(main, t, name="Backup Batch")
    slot = TimetableSlot(batch_id=batch.id, weekday=0, start_time=time(9, 30), end_time=time(10, 45))
    db.session.add(slot)
    db.session.add(due)
    inst = Institute.query.first()
    inst.name = "EduManage Backup School"
    db.session.commit()

    # Dashboard & Backup page render cleanly
    assert "/owner/backup" in boss.get("/owner/dashboard").data.decode()
    page = boss.get("/owner/backup")
    assert page.status_code == 200 and "System Backup" in page.data.decode()

    # Download DB-only ZIP and Full ZIP
    r_db = boss.post("/owner/backup/download", data={"include_uploads": "0"})
    assert r_db.status_code == 200 and r_db.mimetype == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_db.data), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names and "database.json" in names
        assert not any(n.startswith("uploads/") for n in names)
        assert not any(".env" in n for n in names)

    r_full = boss.post("/owner/backup/download", data={"include_uploads": "1"})
    assert r_full.status_code == 200 and r_full.mimetype == "application/zip"
    full_zip_bytes = r_full.data
    with zipfile.ZipFile(io.BytesIO(full_zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert f"uploads/students/{s.photo}" in names

    # Save on server, download saved file, delete file, reject traversal
    r_save = boss.post("/owner/backup/create", data={"include_uploads": "1"})
    assert r_save.status_code == 302
    saved_list = os.listdir(app.config["BACKUP_FOLDER"])
    assert len(saved_list) == 1
    saved_name = saved_list[0]
    assert boss.get(f"/owner/backup/file/{saved_name}").status_code == 200
    assert boss.get("/owner/backup/file/..%2F.env").status_code == 404

    # Mutate data + wipe uploaded file before restoring
    s.full_name = "Corrupted Temp"
    extra = mk_student(main, "Should Disappear")
    due.amount = Decimal("9999.00")
    inst.name = "Changed Institute"
    db.session.commit()
    photo_path = os.path.join(app.config["UPLOAD_FOLDER"], "students", s.photo)
    os.remove(photo_path)
    assert not os.path.exists(photo_path)

    # Restore refused without explicit confirmation checkbox
    r_no_confirm = boss.post(
        "/owner/backup/restore",
        data={"backup_file": (io.BytesIO(full_zip_bytes), "backup.zip")},
        content_type="multipart/form-data",
    )
    assert r_no_confirm.status_code == 302
    assert any("confirmation" in m for m in flashes(boss))

    # Corrupt checksum ZIP is rejected without touching DB
    tampered = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(full_zip_bytes), "r") as src_z, zipfile.ZipFile(tampered, "w") as dst_z:
        for item in src_z.infolist():
            body = src_z.read(item.filename)
            if item.filename == "manifest.json":
                m = json.loads(body.decode())
                m["database_sha256"] = "0" * 64
                body = json.dumps(m).encode()
            dst_z.writestr(item.filename, body)
    tampered.seek(0)
    boss.post(
        "/owner/backup/restore",
        data={"confirm_restore": "1", "backup_file": (tampered, "bad.zip")},
        content_type="multipart/form-data",
    )
    assert any("checksum" in m.lower() for m in flashes(boss))
    db.session.expire_all()
    assert Institute.query.first().name == "Changed Institute"

    # Real restore from saved server backup restores records + Decimal + uploaded file
    r_res = boss.post("/owner/backup/restore", data={"confirm_restore": "1", "saved_name": saved_name})
    assert r_res.status_code == 302
    assert any("System restored" in m for m in flashes(boss))
    db.session.expire_all()
    assert Institute.query.first().name == "EduManage Backup School"
    restored_s = Student.query.filter_by(full_name="Asha Original").one()
    assert restored_s.photo == s.photo and os.path.exists(photo_path)
    assert Student.query.filter_by(full_name="Should Disappear").count() == 0
    restored_due = FeeDue.query.filter_by(period_key="bkp-1").one()
    assert restored_due.amount == Decimal("2500.50")
    restored_slot = TimetableSlot.query.filter_by(batch_id=batch.id).one()
    assert restored_slot.start_time == time(9, 30) and restored_slot.end_time == time(10, 45)

    # Delete saved backup cleanly
    r_del = boss.post(f"/owner/backup/delete/{saved_name}")
    assert r_del.status_code == 302
    assert not os.path.exists(os.path.join(app.config["BACKUP_FOLDER"], saved_name))


def test_backup_cli_and_role_restrictions(client, app):
    main_branch()
    # Non-owner roles cannot access backup endpoints
    ba = admin(client.application.test_client())
    for method, url in [
        ("get", "/owner/backup"),
        ("post", "/owner/backup/download"),
        ("post", "/owner/backup/create"),
        ("post", "/owner/backup/restore"),
    ]:
        assert getattr(ba, method)(url).status_code == 403

    anon = client.application.test_client()
    assert anon.get("/owner/backup").status_code == 302

    # CLI backup-create and backup-restore work cleanly
    runner = app.test_cli_runner()
    res1 = runner.invoke(args=["backup-create"])
    assert res1.exit_code == 0 and "Created edumanage-backup-full-" in res1.output
    fn = res1.output.split("Created ")[1].split(" ")[0]
    zip_path = os.path.join(app.config["BACKUP_FOLDER"], fn)
    res2 = runner.invoke(args=["backup-restore", zip_path, "--yes"])
    assert res2.exit_code == 0 and "Restored" in res2.output
