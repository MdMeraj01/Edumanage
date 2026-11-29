"""Tests for student/parent portal reviews, public website reviews, out-of-5 rating summary, and CMS moderation."""
from extensions import db
from app.models import Parent, StudentParent, Testimonial
from conftest import login, make_user
from test_batches import main_branch, mk_student


def _anon(client):
    return client.application.test_client()


def _mk_student_user(username="stud1", class_name="Class 10"):
    u = make_user("student", username)
    st = mk_student(main_branch(), name=u.full_name)
    st.user_id = u.id
    st.class_name = class_name
    db.session.commit()
    return u, st


def _mk_parent_user(username="par1", child=None):
    u = make_user("parent", username)
    p = Parent(parent_code=f"PAR-{username}", user_id=u.id, full_name=u.full_name, phone="9876543210",
               phone_key="9876543210")
    db.session.add(p)
    db.session.flush()
    if child is not None:
        db.session.add(StudentParent(parent_id=p.id, student_id=child.id, relation="Father"))
    db.session.commit()
    return u, p


def test_student_and_parent_can_submit_update_and_delete_reviews(client):
    _, st = _mk_student_user("aarav", "Class 10")
    _mk_parent_user("meera", child=st)
    make_user("teacher", "teach1")

    sc = _anon(client)
    login(sc, "aarav")
    assert "Write a review" in sc.get("/student/dashboard").data.decode()
    assert sc.get("/parent/review").status_code == 403

    r = sc.post("/student/review", data={"rating": "4", "role_text": "", "text": "Great doubt solving sessions!"},
                follow_redirects=True)
    assert r.status_code == 200 and "Live on website (4 / 5)" in r.data.decode()
    rev = Testimonial.query.filter_by(name="Aarav").one()
    assert rev.source == "student" and rev.rating == 4 and rev.published is True
    assert rev.role_text == "Student · Class 10"

    # Update existing review instead of duplicating
    sc.post("/student/review", data={"rating": "5", "role_text": "Topper batch student",
                                     "text": "Updated: best teachers and weekly tests!"}, follow_redirects=True)
    assert Testimonial.query.count() == 1
    db.session.refresh(rev)
    assert rev.rating == 5 and rev.role_text == "Topper batch student"

    # Parent submits a 4/5 review from parent portal
    pc = _anon(client)
    login(pc, "meera")
    assert "Write a review" in pc.get("/parent/dashboard").data.decode()
    pc.post("/parent/review", data={"rating": "4", "role_text": "", "text": "Regular parent updates are helpful."},
            follow_redirects=True)
    assert Testimonial.query.count() == 2

    # Check out-of-5 summary on public home & /reviews
    pub = _anon(client)
    home = pub.get("/").data.decode()
    reviews_page = pub.get("/reviews").data.decode()
    assert "4.5" in home and "/ 5" in home and "Based on 2 reviews" in home
    assert "Verified student" in reviews_page and "Verified parent" in reviews_page
    assert "5 / 5" in reviews_page and "4 / 5" in reviews_page

    # Student can delete own review
    sc.post("/student/review/delete", follow_redirects=True)
    assert Testimonial.query.count() == 1

    # Teacher cannot access student/parent review endpoints
    tc = _anon(client)
    login(tc, "teach1")
    assert tc.get("/student/review").status_code == 403
    assert tc.get("/parent/review").status_code == 403


def test_public_website_review_moderation_and_validation(client):
    make_user("owner", "boss")
    _, st = _mk_student_user("neha", "Class 12")
    pub = _anon(client)

    # Empty site still serves /reviews cleanly
    assert pub.get("/reviews").status_code == 200

    # Invalid rating / empty text rejected
    pub.post("/reviews", data={"name": "Visitor", "rating": "7", "text": "Nope"})
    pub.post("/reviews", data={"name": "Visitor", "rating": "5", "text": "   "})
    # Honeypot silently skipped
    pub.post("/reviews", data={"name": "Bot", "rating": "5", "text": "Buy spam", "website": "http://spam.example"})
    assert Testimonial.query.count() == 0

    # Valid public visitor review starts as pending (published=False)
    r = pub.post("/reviews", data={"name": "Rohan K", "role_text": "Parent", "rating": "4", "text": "Good discipline!"},
                 follow_redirects=True)
    assert r.status_code == 200 and "once approved" in r.data.decode()
    rev = Testimonial.query.one()
    assert rev.source == "website" and rev.published is False and rev.rating == 4
    assert "Good discipline!" not in pub.get("/reviews").data.decode()

    # Owner sees pending review in CMS & approves it
    boss = _anon(client)
    login(boss, "boss")
    assert "1 pending" in boss.get("/cms/").data.decode()
    pending_list = boss.get("/cms/testimonials/?status=pending").data.decode()
    assert "Rohan K" in pending_list and "4 / 5" in pending_list
    boss.post(f"/cms/testimonials/{rev.id}/toggle", follow_redirects=True)
    db.session.refresh(rev)
    assert rev.published is True
    assert "Good discipline!" in pub.get("/reviews").data.decode()
    assert "4.0" in pub.get("/reviews").data.decode()

    # Logged-in student submits on /reviews -> verified & live; if owner hides it, editing keeps it hidden
    sc = _anon(client)
    login(sc, "neha")
    sc.post("/reviews", data={"name": "Ignored Name", "rating": "5", "text": "Clean classrooms."}, follow_redirects=True)
    srev = Testimonial.query.filter_by(user_id=st.user_id).one()
    assert srev.name == "Neha" and srev.source == "student" and srev.published is True

    boss.post(f"/cms/testimonials/{srev.id}/toggle", follow_redirects=True)
    db.session.refresh(srev)
    assert srev.published is False
    sc.post("/student/review", data={"rating": "5", "role_text": "Student", "text": "Edited while hidden"},
            follow_redirects=True)
    db.session.refresh(srev)
    assert srev.published is False

    # Owner can edit & delete reviews
    boss.post(f"/cms/testimonials/{rev.id}/edit", data={
        "name": "Rohan Kulkarni", "role_text": "Parent of Class 9", "text": "Very disciplined classes.",
        "rating": "5", "sort_order": "0", "published": "1",
    }, follow_redirects=True)
    db.session.refresh(rev)
    assert rev.name == "Rohan Kulkarni" and rev.rating == 5
    boss.post(f"/cms/testimonials/{rev.id}/delete", follow_redirects=True)
    assert db.session.get(Testimonial, rev.id) is None
