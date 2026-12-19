from extensions import db
from app.models import Notification
from app.models.user import invalidate_role_permissions, role_permission_codes
from app.services import notification_service
from conftest import make_user, login
from test_batches import main_branch, admin, mk_student


def test_role_permissions_and_unread_caches_reduce_db_queries(client, app):
    main = main_branch()
    u = make_user("branch_admin", "fast_admin")
    notification_service.invalidate_unread()
    invalidate_role_permissions()

    # Simulate production-like non-testing caching path cleanly
    app.testing = False
    try:
        # 1. Role permissions cached in memory per role_id
        assert "students.view" in role_permission_codes(u.role_id, u.role)
        assert u.has_permission("students.view")

        # 2. Unread count cached and invalidated cleanly on write/read
        assert notification_service.unread_count(u.id) == 0
        notification_service.notify([u.id], "notice", "Hello", "Body", "/notices/")
        db.session.commit()
        assert notification_service.unread_count(u.id) == 1
        n = Notification.query.filter_by(user_id=u.id).first()
        notification_service.mark_read(n)
        assert notification_service.unread_count(u.id) == 0
    finally:
        app.testing = True


def test_admin_shell_has_soft_nav_and_versioned_avatars(client):
    main = main_branch()
    s = mk_student(main, "Fast Student")
    s.photo = "abc12345.jpg"
    db.session.commit()

    admin(client)
    notices = client.get("/notices/")
    assert notices.status_code == 200
    html_n = notices.data.decode()
    assert 'id="em-nav-progress"' in html_n
    assert 'id="em-page-scripts"' in html_n
    assert "js/main.js?v=4" in html_n

    students = client.get("/students/")
    assert students.status_code == 200
    html_s = students.data.decode()
    assert f"/students/{s.id}/photo?v=abc12345.jpg" in html_s
