import io
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from PIL import Image
from extensions import db
from app.models import (SitePage, SitePost, WebCourse, WebFaculty, Achiever, Testimonial, Faq, GalleryAlbum, GalleryPhoto,
                        Enquiry, BranchGeo, InstituteSetting)
from app.services import site_service
from app.utils.html_sanitize import clean_html
from conftest import make_user, login, add_branch, flashes
from test_batches import mk_teacher, mk_student, main_branch

TODAY = None


def today():
    return site_service.today()


# ------------------------------------------------------------------ helpers
def anon(client):
    return client.application.test_client()


def owner(client):
    make_user("owner", "boss")
    c = anon(client)
    login(c, "boss")
    return c


def png(w=100, h=80, color=(200, 30, 30), name="pic.png", mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, (w, h), color).save(buf, "PNG")
    buf.seek(0)
    return (buf, name)


def upload_dir(client):
    return os.path.join(client.application.config["UPLOAD_FOLDER"], "site")


def site_files(client):
    d = upload_dir(client)
    return sorted(os.listdir(d)) if os.path.exists(d) else []


BASE = {
    "pages": {"title": "Fees", "published": "1"},
    "news": {"title": "Open day", "category": "news", "published_on": "", "published": "1"},
    "courses": {"title": "NEET Foundation", "published": "1"},
    "faculty": {"name": "Meera Rao", "published": "1"},
    "achievers": {"name": "Asha K", "published": "1"},
    "testimonials": {"name": "Parent A", "text": "Very good teaching", "rating": "5", "published": "1"},
    "faqs": {"question": "How to join?", "answer": "Send an enquiry.", "published": "1"},
    "albums": {"title": "Annual day", "published": "1"},
}


def add(c, key, **kw):
    data = dict(BASE[key])
    if key == "news":
        data["published_on"] = today().isoformat()
    data.update(kw)
    data = {k: v for k, v in data.items() if v is not None}
    return c.post(f"/cms/{key}/new", data=data, content_type="multipart/form-data")


def last(model):
    return model.query.order_by(model.id.desc()).first()


def settings_post(c, **kw):
    data = {"show_courses": "1", "show_faculty": "1", "show_achievers": "1", "show_testimonials": "1", "show_gallery": "1",
            "show_news": "1", "show_faqs": "1"}
    data.update(kw)
    return c.post("/cms/settings", data={k: v for k, v in data.items() if v is not None}, content_type="multipart/form-data")


def get_setting(name):
    row = InstituteSetting.query.filter_by(key=f"site.{name}").first()
    return row.value if row else None


# ------------------------------------------------------------------ the sanitiser (what stops stolen logins)
def test_rich_text_never_keeps_scripts_or_dangerous_links():
    bad = ['<script>alert(1)</script>hello', '<img src=x onerror=alert(1)>', '<a href="javascript:alert(1)">x</a>',
           '<a href=" jav&#x09;ascript:alert(1)">x</a>', '<svg onload=alert(1)>', '<iframe src="https://evil.com"></iframe>',
           '<style>body{display:none}</style>t', '<a href="https://x.com" onclick="evil()">x</a>',
           '<img src="data:image/svg+xml;base64,PHN2Zz4=">', '<p onmouseover=alert(1)>hi</p>', '<a href="//evil.com">x</a>',
           '<form action=/x><input></form>', '<meta http-equiv="refresh" content="0;url=https://evil.com">']
    for html in bad:
        out = clean_html(html).lower()
        for evil in ("<script", "onerror", "onclick", "onmouseover", "onload", "javascript:", "data:", "<iframe", "<style",
                     "<form", "<meta", "<svg", 'href="//'):
            assert evil not in out, (html, out)
    assert clean_html('<b>bold <i>it</b></i>') == '<strong>bold <em>it</em></strong>'
    assert clean_html('<a href="https://good.com">ok</a>') == \
        '<a href="https://good.com" target="_blank" rel="noopener noreferrer nofollow">ok</a>'
    assert clean_html("1 < 2 & 3 > 2") == "1 &lt; 2 &amp; 3 &gt; 2"
    assert clean_html('<h1>Title</h1>') == "<h2>Title</h2>"


# ------------------------------------------------------------------ the public pages
def test_every_public_page_works_on_an_empty_site(client):
    pub = anon(client)
    for path in ("/", "/about", "/courses", "/faculty", "/results", "/gallery", "/news", "/faq", "/contact", "/enquire/",
                 "/sitemap.xml", "/robots.txt", "/offline", "/manifest.webmanifest"):
        r = pub.get(path)
        assert r.status_code == 200, path
    html = pub.get("/").data
    assert b"<title>" in html and b'rel="canonical"' in html and b'rel="manifest"' in html and b"og:title" in html
    for path in ("/courses/nope", "/news/nope", "/gallery/nope", "/p/nope"):
        assert pub.get(path).status_code == 404, path
    assert b"/courses" not in pub.get("/").data.split(b"<footer")[0].split(b'id="menu"')[1].split(b"</nav>")[0]   # no empty sections in the menu


def test_home_shows_login_or_dashboard_and_the_phone_app_skips_the_website(client):
    pub = anon(client)
    page = pub.get("/").data
    assert b"Login" in page and b"Dashboard" not in page
    assert pub.get("/?source=pwa").status_code == 302 and "/login" in pub.get("/?source=pwa").headers["Location"]
    make_user("student", "asha")
    sc = anon(client)
    login(sc, "asha")
    page = sc.get("/").data
    assert b"Dashboard" in page and b"/student/dashboard" in page
    assert sc.get("/?source=pwa").status_code == 302 and "/student/dashboard" in sc.get("/?source=pwa").headers["Location"]


# ------------------------------------------------------------------ who may edit
def test_only_the_owner_can_edit_the_website(client):
    assert anon(client).get("/cms/").status_code == 302
    for role in ("branch_admin", "accountant", "teacher", "student", "parent"):
        make_user(role, f"{role}1")
        c = anon(client)
        login(c, f"{role}1")
        assert c.get("/cms/").status_code == 403, role
        assert c.get("/cms/settings").status_code == 403, role
        assert c.post("/cms/pages/new", data={"title": "Hack", "published": "1"}).status_code == 403, role
        assert c.post("/cms/sample/load").status_code == 403, role
    assert SitePage.query.count() == 0
    boss = owner(client)
    for url in ("/cms/", "/cms/settings", "/cms/pages/", "/cms/news/new", "/cms/albums/"):
        assert boss.get(url).status_code == 200, url
    assert boss.get("/cms/nonsense/").status_code == 404


# ------------------------------------------------------------------ settings
def test_settings_appear_on_the_website(client):
    boss = owner(client)
    r = settings_post(boss, hero_title="Learn with joy", hero_subtitle="Small batches, big results", badge_text="Admissions open",
                      cta_text="Join now", phone="+91 98765 43210", whatsapp="919876543210", email="hello@mos.example",
                      address="12 College Road, Pune", hours="Mon-Sat 8 am - 8 pm", facebook="https://facebook.com/mos",
                      instagram="https://instagram.com/mos", primary_color="#112233", announcement="Admissions open!",
                      announcement_link="https://mos.example/admit", meta_description="Best coaching in Pune", ga_id="G-ABC123XYZ",
                      keywords="coaching, NEET", footer_text="We care.", site_title="Mos Academy - Pune")
    assert r.status_code == 302 and not any("must" in m for m in flashes(boss))
    pub = anon(client)
    home = pub.get("/").data.decode()
    for text in ("Learn with joy", "Small batches, big results", "Admissions open", "Join now", "tel:+919876543210",
                 "https://wa.me/919876543210", "--primary: #112233", "Admissions open!", "https://mos.example/admit",
                 "G-ABC123XYZ", "https://facebook.com/mos", "Best coaching in Pune", "<title>Mos Academy - Pune</title>",
                 'content="coaching, NEET"', "We care."):
        assert text in home, text
    contact = pub.get("/contact").data.decode()
    assert "12 College Road, Pune" in contact and "Mon-Sat 8 am - 8 pm" in contact and "mailto:hello@mos.example" in contact


def test_bad_settings_are_refused_and_nothing_is_half_saved(client):
    boss = owner(client)
    settings_post(boss, hero_title="Original title")
    before = get_setting("hero_title")
    bad_cases = [
        {"primary_color": "red"}, {"facebook": "javascript:alert(1)"}, {"facebook": "facebook.com/x"}, {"ga_id": "<script>"},
        {"phone": "call me maybe"}, {"email": "not-an-email"}, {"map_embed": "https://evil.com/maps"},
        {"announcement_link": "ftp://x.com"}, {"hero_title": "x" * 500},
    ]
    for case in bad_cases:
        r = settings_post(boss, hero_title="Changed title", **case)
        assert r.status_code == 200, case                                   # form shown again with the problem
        assert get_setting("hero_title") == before, case
    assert b"Changed title" not in anon(client).get("/").data


def test_map_accepts_the_google_embed_code_and_nothing_else(client):
    boss = owner(client)
    src = "https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d3783.0!2d73.85!3d18.52"
    settings_post(boss, map_embed=f'<iframe src="{src}" width="600" height="450" style="border:0;"></iframe>')
    page = anon(client).get("/contact").data.decode()
    assert f'src="{src}"' in page and "<iframe" in page
    settings_post(boss, map_embed='<iframe src="https://evil.example.com/x"></iframe>')
    assert get_setting("map_embed") == src


def test_about_text_is_cleaned(client):
    boss = owner(client)
    settings_post(boss, about_title="Who we are", about_text='<p>Hello <b>world</b></p><script>alert(1)</script><a href="javascript:x()">bad</a>',
                  vision="Be the best", mission="Teach well")
    page = anon(client).get("/about").data.decode()
    assert "Who we are" in page and "<strong>world</strong>" in page and "Be the best" in page and "Teach well" in page
    assert "<script>alert" not in page and "javascript:x" not in page


def test_settings_pictures_upload_replace_remove_and_validate(client):
    boss = owner(client)
    settings_post(boss, hero_image=png(3000, 2000, name="hero.png"))
    name = get_setting("hero_image")
    assert name and name.endswith(".webp")                                   # re-encoded to WebP, never the user's own file name
    with Image.open(os.path.join(upload_dir(client), name)) as on_disk:
        assert max(on_disk.size) == 1600                                     # shrunk
    assert f"/site-media/{name}" in anon(client).get("/").data.decode()
    settings_post(boss, hero_image=png(50, 50, name="new.png"))
    new_name = get_setting("hero_image")
    assert new_name != name and site_files(client) == [new_name]            # the old picture is deleted
    settings_post(boss, hero_image=(io.BytesIO(b"not a picture"), "fake.png"))
    assert get_setting("hero_image") == new_name
    for bad in ("evil.svg", "run.exe", "photo.gif", "noext"):
        settings_post(boss, hero_image=(io.BytesIO(b"GIF89a"), bad))
        assert get_setting("hero_image") == new_name, bad
    settings_post(boss, hero_image=(io.BytesIO(b"0" * (7 * 1024 * 1024)), "huge.png"))
    assert get_setting("hero_image") == new_name
    settings_post(boss, remove_hero_image="1")
    assert get_setting("hero_image") == "" and site_files(client) == []


def test_transparent_pictures_stay_png(client):
    boss = owner(client)
    settings_post(boss, og_image=png(40, 40, (10, 20, 30, 0), name="logo.png", mode="RGBA"))
    og_name = get_setting("og_image")
    assert og_name.endswith(".webp")
    with Image.open(os.path.join(upload_dir(client), og_name)) as saved:
        assert saved.mode == "RGBA" and saved.getchannel("A").getextrema()[0] < 255


def test_numbers_manual_and_live(client):
    boss = owner(client)
    settings_post(boss, stat1_value="15+", stat1_label="Years", stat2_value="2000", stat2_label="Students")
    page = anon(client).get("/").data.decode()
    assert "<b>15+</b><span>Years</span>" in page and "<b>2000</b><span>Students</span>" in page
    main = main_branch()
    mk_student(main, "Asha")
    mk_student(main, "Bilal")
    mk_teacher(main)
    settings_post(boss, stats_auto="1", stat1_value="99", stat1_label="Ignored")
    page = anon(client).get("/").data.decode()
    assert "<b>2+</b><span>Students</span>" in page and "<b>1+</b><span>Teachers</span>" in page and "Ignored" not in page


# ------------------------------------------------------------------ pages
def test_pages_are_safe_sluggable_and_can_be_hidden(client):
    boss = owner(client)
    add(boss, "pages", title="Fee <b>Structure</b> & more", slug="", body='<p>Pay on time</p><script>alert(1)</script><a href="javascript:evil()">x</a>',
        show_in_menu="1", menu_order="1", meta_description="How fees work")
    page = last(SitePage)
    assert page.slug == "fee-b-structure-b-more" and "<script" not in page.body and "javascript:" not in page.body
    pub = anon(client)
    html = pub.get(f"/p/{page.slug}").data.decode()
    assert "Fee &lt;b&gt;Structure&lt;/b&gt; &amp; more" in html and "Pay on time" in html and 'content="How fees work"' in html
    assert f'href="/p/{page.slug}"' in pub.get("/").data.decode()            # in the top menu
    assert f"/p/{page.slug}" in pub.get("/sitemap.xml").data.decode()
    # same address twice, a reserved word, an empty title
    n = SitePage.query.count()
    add(boss, "pages", title="Another", slug=page.slug)
    add(boss, "pages", title="Reserved", slug="new")
    add(boss, "pages", title="   ")
    assert SitePage.query.count() == n
    # a nice address is made from whatever is typed; editing keeps the page's own address
    add(boss, "pages", title="Rules", slug="Our Rules & Info!")
    assert last(SitePage).slug == "our-rules-info"
    boss.post(f"/cms/pages/{page.id}/edit", data={"title": "Fees now", "slug": page.slug, "body": "<p>New</p>", "published": "1"})
    db.session.refresh(page)
    assert page.title == "Fees now" and "New" in page.body
    boss.post(f"/cms/pages/{page.id}/toggle")                                # hide it
    assert pub.get(f"/p/{page.slug}").status_code == 404
    assert f"/p/{page.slug}" not in pub.get("/").data.decode() and f"/p/{page.slug}" not in pub.get("/sitemap.xml").data.decode()
    boss.post(f"/cms/pages/{page.id}/delete")
    assert SitePage.query.filter_by(id=page.id).count() == 0


# ------------------------------------------------------------------ news
def test_news_dates_pinning_types_and_pictures(client):
    boss = owner(client)
    pub = anon(client)
    add(boss, "news", title="Old news", published_on=(today() - timedelta(days=5)).isoformat())
    add(boss, "news", title="Pinned news", pinned="1", published_on=(today() - timedelta(days=9)).isoformat())
    add(boss, "news", title="Sports day", category="event", event_date=(today() + timedelta(days=10)).isoformat(),
        summary="Come and cheer", cover=png(300, 200, name="cover.png"))
    add(boss, "news", title="Coming soon", published_on=(today() + timedelta(days=3)).isoformat())     # scheduled
    add(boss, "news", title="Hidden", published="")
    page = pub.get("/news").data.decode()
    assert page.index("Pinned news") < page.index("Sports day") < page.index("Old news")
    assert "Coming soon" not in page and "Hidden" not in page and "Come and cheer" in page
    only_events = pub.get("/news?type=event").data.decode()
    assert "Sports day" in only_events and "Old news" not in only_events
    sports, soon, hidden = (SitePost.query.filter_by(title=t).one() for t in ("Sports day", "Coming soon", "Hidden"))
    assert pub.get(f"/news/{sports.slug}").status_code == 200 and b"Event on" in pub.get(f"/news/{sports.slug}").data
    assert pub.get(f"/news/{soon.slug}").status_code == 404 and pub.get(f"/news/{hidden.slug}").status_code == 404
    sitemap = pub.get("/sitemap.xml").data.decode()
    assert f"/news/{sports.slug}" in sitemap and f"/news/{soon.slug}" not in sitemap
    assert sports.cover and sports.cover in site_files(client)
    boss.post(f"/cms/news/{sports.id}/delete")
    assert sports.cover not in site_files(client)                            # its picture goes with it
    boss.post(f"/cms/news/{soon.id}/edit", data={"title": "Coming soon", "slug": soon.slug, "category": "news",
                                                 "published_on": today().isoformat(), "published": "1"})
    assert pub.get(f"/news/{soon.slug}").status_code == 200


def test_news_list_is_paged(client):
    boss = owner(client)
    for i in range(11):
        add(boss, "news", title=f"Item {i:02d}", published_on=(today() - timedelta(days=i)).isoformat())
    pub = anon(client)
    assert pub.get("/news").data.decode().count('class="card rv"') == 9
    assert "Item 10" in pub.get("/news?page=2").data.decode()
    assert pub.get("/news?page=99").status_code == 200


# ------------------------------------------------------------------ courses and the enquiry link
def test_courses_enquiry_prefill_and_structured_data(client):
    boss = owner(client)
    add(boss, "courses", title="NEET Foundation <1>", tagline="Start early", audience="Class 11", duration="2 years",
        fee_text="From Rs 1,500", highlights="Test series\n\n  Mentor   for everyone \nStudy material", syllabus="Physics\nChemistry",
        description="<p>Complete plan</p>", featured="1", badge="New batch")
    course = last(WebCourse)
    assert course.highlight_list == ["Test series", "Mentor for everyone", "Study material"]
    pub = anon(client)
    detail = pub.get(f"/courses/{course.slug}").data.decode()
    for text in ("Start early", "Class 11", "2 years", "From Rs 1,500", "Test series", "Chemistry", "Complete plan", "New batch"):
        assert text in detail, text
    assert "/enquire/?course=NEET+Foundation+%3C1%3E" in detail or "/enquire/?course=NEET%20Foundation%20%3C1%3E" in detail
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', detail, re.S).group(1))
    assert ld["@type"] == "Course" and ld["name"] == "NEET Foundation <1>"
    assert "NEET Foundation &lt;1&gt;" in pub.get("/courses").data.decode() and "NEET Foundation" in pub.get("/").data.decode()
    # the enquiry form opens with the course already filled in (and safely escaped)
    form = pub.get("/enquire/", query_string={"course": "NEET Foundation <1>"}).data.decode()
    assert 'value="NEET Foundation &lt;1&gt;"' in form
    main = main_branch()
    pub.post("/enquire/", data={"branch_id": str(main.id), "student_name": "Rohan", "phone": "9811111111",
                                "class_interest": "NEET Foundation", "website": ""})
    e = Enquiry.query.one()
    assert e.class_interest == "NEET Foundation" and e.source == "website"
    # a menu entry appears once there is a course; a hidden course disappears
    assert 'href="/courses"' in pub.get("/").data.decode()
    boss.post(f"/cms/courses/{course.id}/toggle")
    assert pub.get(f"/courses/{course.slug}").status_code == 404 and 'href="/courses"' not in pub.get("/").data.decode().split("<footer")[0]


def test_list_fields_have_limits(client):
    boss = owner(client)
    add(boss, "courses", title="Too many", highlights="\n".join(f"line {i}" for i in range(16)))
    add(boss, "courses", title="Long line", highlights="x" * 130)
    add(boss, "courses", title="Fine", highlights="\n".join(f"line {i}" for i in range(15)))
    assert [c.title for c in WebCourse.query.all()] == ["Fine"]


# ------------------------------------------------------------------ people, results, testimonials, FAQs
def test_faculty_results_testimonials_and_faqs(client):
    boss = owner(client)
    pub = anon(client)
    add(boss, "faculty", name="Zed Teacher", role_title="Physics", qualification="M.Sc", experience="9 years", sort_order="2", photo=png(60, 60))
    add(boss, "faculty", name="Amy Teacher", role_title="Maths", sort_order="1")
    add(boss, "faculty", name="Hidden Teacher", published="")
    page = pub.get("/faculty").data.decode()
    assert page.index("Amy Teacher") < page.index("Zed Teacher") and "Hidden Teacher" not in page and "9 years" in page
    add(boss, "achievers", name="Topper One", headline="AIR 245 in NEET", year="2026", course_name="NEET", featured="1")
    assert "AIR 245 in NEET" in pub.get("/results").data.decode() and "Topper One" in pub.get("/").data.decode()
    add(boss, "testimonials", name="Parent B", role_text="Parent of Class 9", text="Great teachers", rating="4")
    home = pub.get("/").data.decode()
    assert "Great teachers" in home and home.count('class="stars"') == 1 and 'aria-label="4 out of 5 stars"' in home
    n = Testimonial.query.count()
    for rating in ("0", "6", "x"):
        add(boss, "testimonials", name="Bad", text="x", rating=rating)
    add(boss, "testimonials", name="No text", text="")
    assert Testimonial.query.count() == n
    add(boss, "faqs", question="Is there a demo class?", answer="Yes, call us.")
    assert "Is there a demo class?" in pub.get("/faq").data.decode() and "Yes, call us." in pub.get("/").data.decode()
    add(boss, "faqs", question="", answer="x")
    assert Faq.query.count() == 1


def test_home_sections_can_be_switched_off_and_menu_follows_content(client):
    boss = owner(client)
    add(boss, "faculty", name="Amy Teacher")
    add(boss, "courses", title="Maths")
    pub = anon(client)
    home = pub.get("/").data.decode()
    assert "Amy Teacher" in home and 'href="/faculty"' in home and 'href="/courses"' in home
    assert 'href="/gallery"' not in home and 'href="/results"' not in home                 # nothing to show: no menu entry
    settings_post(boss, show_faculty=None)                                                  # unchecked
    home = pub.get("/").data.decode()
    assert "Amy Teacher" not in home and 'href="/faculty"' not in home.split("<footer")[0]
    assert "/faculty" not in pub.get("/sitemap.xml").data.decode()


# ------------------------------------------------------------------ gallery
def test_gallery_albums_photos_covers_and_cleanup(client):
    boss = owner(client)
    pub = anon(client)
    add(boss, "albums", title="Annual day", description="Fun!")
    album = last(GalleryAlbum)
    assert pub.get("/gallery").data.count(b"Annual day") == 0 and pub.get(f"/gallery/{album.slug}").status_code == 404   # no photos yet
    r = boss.post(f"/cms/albums/{album.id}/photos", data={"photos": [png(200, 100, name="a.png"), png(100, 100, name="b.png"),
                                                                    png(120, 90, name="c.png")]}, content_type="multipart/form-data")
    db.session.refresh(album)
    assert len(album.photos) == 3 and len(site_files(client)) == 3
    gallery = pub.get("/gallery").data.decode()
    assert "Annual day" in gallery and "3 photos" in gallery and f"/site-media/{album.photos[0].filename}" in gallery
    page = pub.get(f"/gallery/{album.slug}").data.decode()
    assert page.count("data-lightbox") == 3
    assert page.count('property="og:image"') == 1
    assert "data-lightbox" in pub.get("/").data.decode()
    # cover and caption
    second = album.photos[1]
    boss.post(f"/cms/photos/{second.id}/cover")
    boss.post(f"/cms/photos/{second.id}/caption", data={"caption": "Prize giving"})
    db.session.refresh(album)
    assert album.cover_file == second.filename and "Prize giving" in pub.get(f"/gallery/{album.slug}").data.decode()
    # deleting the cover photo falls back to the first one
    boss.post(f"/cms/photos/{second.id}/delete")
    db.session.refresh(album)
    assert album.cover is None and len(album.photos) == 2 and len(site_files(client)) == 2
    # one bad file means nothing is added
    boss.post(f"/cms/albums/{album.id}/photos", data={"photos": [png(50, 50, name="ok.png"), (io.BytesIO(b"junk"), "bad.png")]},
              content_type="multipart/form-data")
    db.session.refresh(album)
    assert len(album.photos) == 2 and len(site_files(client)) == 2
    boss.post(f"/cms/albums/{album.id}/photos", data={"photos": [png(10, 10, name=f"{i}.png") for i in range(31)]},
              content_type="multipart/form-data")
    assert len(site_files(client)) == 2
    boss.post(f"/cms/albums/{album.id}/photos", data={}, content_type="multipart/form-data")       # nothing chosen
    # deleting the album removes every file
    boss.post(f"/cms/albums/{album.id}/delete")
    assert GalleryPhoto.query.count() == 0 and site_files(client) == []


# ------------------------------------------------------------------ one pass over every editable thing
def test_every_content_type_can_be_created_hidden_shown_and_deleted(client):
    boss = owner(client)
    models = {"pages": SitePage, "news": SitePost, "courses": WebCourse, "faculty": WebFaculty, "achievers": Achiever,
              "testimonials": Testimonial, "faqs": Faq, "albums": GalleryAlbum}
    for key, model in models.items():
        assert boss.get(f"/cms/{key}/").status_code == 200 and boss.get(f"/cms/{key}/new").status_code == 200, key
        r = add(boss, key)
        assert r.status_code == 302 and model.query.count() == 1, (key, [m for m in flashes(boss)][-1:])
        obj = last(model)
        assert boss.get(f"/cms/{key}/{obj.id}/edit").status_code == 200, key
        boss.post(f"/cms/{key}/{obj.id}/toggle")
        db.session.refresh(obj)
        assert obj.published is False, key
        boss.post(f"/cms/{key}/{obj.id}/toggle")
        db.session.refresh(obj)
        assert obj.published is True, key
        boss.post(f"/cms/{key}/{obj.id}/delete")
        assert model.query.count() == 0, key
        assert boss.post(f"/cms/{key}/99999/delete").status_code == 404


# ------------------------------------------------------------------ sample content
def test_sample_content_loads_once_and_removes_only_itself(client):
    boss = owner(client)
    pub = anon(client)
    boss.post("/cms/pages/new", data={"title": "My own page", "published": "1"})
    boss.post("/cms/faqs/new", data={"question": "My own question?", "answer": "Mine.", "published": "1"})
    boss.post("/cms/sample/load")
    assert WebCourse.query.filter_by(is_sample=True).count() >= 3
    home = pub.get("/").data.decode()
    assert "Foundation (Class 8 to 10)" in home and "Years of teaching" in home and 'href="/courses"' in home
    assert pub.get("/p/privacy-policy").status_code == 200 and pub.get("/p/terms").status_code == 200
    count = sum(m.query.count() for m in site_service.SAMPLE_MODELS)
    boss.post("/cms/sample/load")
    assert sum(m.query.count() for m in site_service.SAMPLE_MODELS) == count                  # loading twice adds nothing
    assert any("already there" in m for m in flashes(boss))
    boss.post("/cms/sample/remove")
    assert WebCourse.query.count() == 0 and SitePage.query.filter_by(title="My own page").count() == 1
    assert Faq.query.filter_by(question="My own question?").count() == 1 and Faq.query.count() == 1
    home = pub.get("/").data.decode()
    assert "Foundation (Class 8 to 10)" not in home and "Years of teaching" not in home


def test_numbers_typed_by_the_owner_survive_sample_removal(client):
    boss = owner(client)
    settings_post(boss, stat1_value="7+", stat1_label="Own number")
    boss.post("/cms/sample/load")
    assert get_setting("stat1_value") == "7+"                                                # sample never overwrites
    boss.post("/cms/sample/remove")
    assert get_setting("stat1_value") == "7+"


# ------------------------------------------------------------------ search engines and sharing
def test_sitemap_robots_and_social_tags(client):
    boss = owner(client)
    add(boss, "courses", title="Maths")
    add(boss, "news", title="Big news")
    add(boss, "pages", title="Admission")
    add(boss, "courses", title="Secret course", published="")
    pub = anon(client)
    xml = pub.get("/sitemap.xml")
    assert xml.mimetype == "application/xml"
    tree = ET.fromstring(xml.data)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [e.text for e in tree.findall("s:url/s:loc", ns)]
    assert "http://localhost/" in locs and "http://localhost/contact" in locs and "http://localhost/courses/maths" in locs
    assert "http://localhost/news/big-news" in locs and "http://localhost/p/admission" in locs
    assert not any("secret-course" in loc for loc in locs)
    assert tree.find("s:url/s:lastmod", ns) is not None
    client.application.config["PUBLIC_BASE_URL"] = "https://mos.example.com"
    try:
        assert "https://mos.example.com/about" in pub.get("/sitemap.xml").data.decode()
        assert 'href="https://mos.example.com/about"' in pub.get("/about").data.decode()
        assert "Sitemap: https://mos.example.com/sitemap.xml" in pub.get("/robots.txt").data.decode()
    finally:
        client.application.config["PUBLIC_BASE_URL"] = ""
    robots = pub.get("/robots.txt").data.decode()
    assert "Disallow: /\n" in robots and "Allow: /about" in robots and "Allow: /$" in robots and "Sitemap:" in robots
    home = pub.get("/").data.decode()
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S).group(1))
    assert ld["@type"] == "EducationalOrganization" and ld["url"].startswith("http")
    assert 'property="og:site_name"' in home and 'name="description"' in home
    assert b'content="noindex' in pub.post("/enquire/", data={"student_name": "x", "phone": "9811111111", "website": "bot"}).data


def test_contact_page_lists_branches_with_directions(client):
    main = main_branch()
    main.phone, main.address, main.city = "0240-1111111", "1 Main Road", "Pune"
    city = add_branch("CITY1", "City Branch")
    city.address, city.city = "5 Market Street", "Nashik"
    db.session.add(BranchGeo(branch_id=main.id, latitude=18.5204, longitude=73.8567, radius_m=100, qr_token="tok-main"))
    db.session.commit()
    page = anon(client).get("/contact").data.decode()
    assert "Main Branch" in page and "City Branch" in page and "tel:0240-1111111" in page and "1 Main Road" in page and "Pune" in page
    assert "destination=18.5204,73.8567" in page and "maps/search/" in page and "5%20Market%20Street" in page.replace("+", "%20")
    form = anon(client).get("/enquire/").data.decode()
    assert "<select" in form and "City Branch" in form                                        # two branches: the visitor chooses


# ------------------------------------------------------------------ pictures
def test_site_media_is_public_cached_and_cannot_leak_other_files(client):
    boss = owner(client)
    settings_post(boss, hero_image=png(80, 60))
    name = get_setting("hero_image")
    pub = anon(client)
    r = pub.get(f"/site-media/{name}")
    assert r.status_code == 200 and r.mimetype == "image/webp" and "max-age=31536000" in r.headers["Cache-Control"]
    assert pub.get("/site-media/nope.jpg").status_code == 404
    assert pub.get("/site-media/..%2Fnot-there").status_code == 404
    folder = client.application.config["UPLOAD_FOLDER"]
    os.makedirs(os.path.join(folder, "students"), exist_ok=True)
    with open(os.path.join(folder, "students", "private.jpg"), "wb") as fh:
        fh.write(b"secret")
    assert pub.get("/site-media/..%2Fstudents%2Fprivate.jpg").status_code == 404
    assert pub.get("/media/site/" + name).status_code == 404                                 # not an open media folder


# ------------------------------------------------------------------ the public enquiry form on the website
def test_enquiry_form_uses_the_website_layout(client):
    main = main_branch()
    pub = anon(client)
    page = pub.get("/enquire/").data.decode()
    assert "site-header" in page and "Admission enquiry" in page and 'name="website"' in page
    assert f'name="branch_id" value="{main.id}"' in page                                     # one branch: no choice needed
    done = pub.post("/enquire/", data={"branch_id": str(main.id), "student_name": "Rohan", "phone": "9811111111", "website": ""})
    assert b"Thank you" in done.data and Enquiry.query.one().student_name == "Rohan"
    bad = pub.post("/enquire/", data={"branch_id": str(main.id), "student_name": "Rohan", "phone": "12", "website": ""})
    assert b"Thank you" not in bad.data and b"at least 10 digits" in bad.data
