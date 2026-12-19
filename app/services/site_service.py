"""Public website + CMS.

- Settings (headline, contact, social, colours, SEO...) live in `institute_settings` under keys `site.<name>`.
- Content (pages, news, courses, faculty, achievers, testimonials, FAQs, gallery) lives in its own tables. Every text field is
  validated here and rich text is cleaned with `clean_html`, so nothing unsafe can be saved from the CMS.
- Images go to uploads/site (public) with random names; they are re-encoded, resized and stripped of camera data.
"""
import io
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace
from urllib.parse import quote
from flask import current_app, has_request_context, request, url_for
from PIL import Image, ImageOps
from sqlalchemy.orm import selectinload
from extensions import db
from app.models import (Institute, InstituteSetting, Branch, BranchGeo, Student, Parent, Teacher, SitePage, SitePost, WebCourse,
                        WebFaculty, Achiever, Testimonial, Faq, GalleryAlbum, GalleryPhoto, NEWS_CATEGORIES)
from app.services.audit_service import log_action
from app.utils.date_utils import local_now
from app.utils.html_sanitize import clean_html, text_of, safe_url

SITE_FOLDER = "site"
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
GA_RE = re.compile(r"^(G|UA|GT)-[A-Za-z0-9\-]{4,20}$")
PHONE_RE = re.compile(r"^[0-9+\-() ]{6,20}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAP_RE = re.compile(r"^https://www\.google\.com/maps/embed\?[A-Za-z0-9\-_%=&.,:;+/!@~$*'()?#\[\]]{10,1500}$")
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
RESERVED_SLUGS = {"new", "edit", "delete", "feed", "rss", "index"}


def today():
    return local_now().date()


# ---------------------------------------------------------------- images
def _compress_site_bytes(raw_bytes, max_px=1600, target_kb=220):
    from app.utils.file_upload import compress_image_bytes
    try:
        probe = Image.open(io.BytesIO(raw_bytes))
        probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as src:
            src.load()
            return compress_image_bytes(src, max_px=max_px, target_kb=target_kb)
    except Exception:
        raise ValueError("This file is not a valid picture.")


def save_site_image(file_storage, max_px=1600):
    """Check it is really an image, fix rotation, compress to WebP KB, and store locally + Cloudinary/DB. Returns the file name."""
    from app.utils.file_upload import persist_upload_bytes
    name = (file_storage.filename or "").lower()
    if "." not in name or name.rsplit(".", 1)[1] not in IMAGE_EXTS:
        raise ValueError("Upload a PNG, JPG or WEBP picture.")
    file_storage.stream.seek(0)
    raw_in = file_storage.stream.read(MAX_IMAGE_BYTES + 1)
    if not raw_in:
        raise ValueError("The picture is empty.")
    if len(raw_in) > MAX_IMAGE_BYTES:
        raise ValueError(f"The picture is too large. Maximum size is {MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    ext, raw = _compress_site_bytes(raw_in, max_px=max_px)
    filename = f"{uuid.uuid4().hex}.{ext}"
    persist_upload_bytes(SITE_FOLDER, filename, raw)
    return filename


def delete_site_image(filename):
    if not filename:
        return
    from app.utils.file_upload import delete_upload
    delete_upload(SITE_FOLDER, filename)


def image_url(filename):
    if not filename:
        return None
    from app.utils import cloudinary_store
    cdn = cloudinary_store.cdn_url(SITE_FOLDER, filename)
    return cdn or url_for("site.media_file", filename=filename)


def has_file(f):
    return f is not None and bool(getattr(f, "filename", ""))


# ---------------------------------------------------------------- settings
def _S(name, label, kind="text", default="", help="", max=200):
    return {"name": name, "label": label, "kind": kind, "default": default, "help": help, "max": max, "required": False,
            "choices": None, "min": None, "maxn": None}


SETTING_GROUPS = [
    ("home", "Home page", [
        _S("badge_text", "Small badge above the headline", help="e.g. Admissions open for 2027-28. Leave empty to hide.", max=60),
        _S("hero_title", "Headline", max=120),
        _S("hero_subtitle", "Sub-headline", "textarea", max=300),
        _S("hero_image", "Main picture", "image", help="A wide picture of your classroom or students works best."),
        _S("cta_text", "Main button text", default="Enquire now", max=30),
        _S("announcement", "Announcement bar", help="A line shown at the very top of every page. Leave empty to hide.", max=160),
        _S("announcement_link", "Announcement link (optional)", "url"),
    ]),
    ("about", "About us", [
        _S("about_title", "Heading", default="About us", max=100),
        _S("about_text", "About text", "rich"),
        _S("vision", "Vision", "textarea", max=500),
        _S("mission", "Mission", "textarea", max=500),
    ]),
    ("stats", "Numbers", [
        _S("stats_auto", "Use live numbers from the system (students, teachers, courses, branches)", "bool", "0"),
        _S("stat1_value", "Number 1", max=20), _S("stat1_label", "Label 1", max=40),
        _S("stat2_value", "Number 2", max=20), _S("stat2_label", "Label 2", max=40),
        _S("stat3_value", "Number 3", max=20), _S("stat3_label", "Label 3", max=40),
        _S("stat4_value", "Number 4", max=20), _S("stat4_label", "Label 4", max=40),
    ]),
    ("contact", "Contact", [
        _S("phone", "Phone", "phone", help="Leave empty to use the institute phone."),
        _S("whatsapp", "WhatsApp number", "phone", help="With country code, e.g. 919876543210. Adds a WhatsApp button."),
        _S("email", "Email", "email", help="Leave empty to use the institute email."),
        _S("address", "Address", "textarea", help="Leave empty to use the institute address.", max=400),
        _S("hours", "Opening hours", help="e.g. Mon-Sat 8 am - 8 pm", max=120),
        _S("map_embed", "Google Map", "map", help="On Google Maps: Share -> Embed a map -> copy HTML. Paste it here.", max=1500),
    ]),
    ("social", "Social media", [
        _S("facebook", "Facebook page", "url"), _S("instagram", "Instagram page", "url"), _S("youtube", "YouTube channel", "url"),
        _S("twitter", "X (Twitter)", "url"), _S("linkedin", "LinkedIn", "url"),
    ]),
    ("sections", "Show on home page", [
        _S("show_courses", "Courses", "bool", "1"), _S("show_faculty", "Faculty", "bool", "1"),
        _S("show_achievers", "Results and toppers", "bool", "1"), _S("show_testimonials", "Testimonials", "bool", "1"),
        _S("show_gallery", "Gallery", "bool", "1"), _S("show_news", "News and events", "bool", "1"),
        _S("show_faqs", "FAQs", "bool", "1"),
    ]),
    ("look", "Colours", [
        _S("primary_color", "Main colour", "color", "#0e7c7b", help="Buttons, links and highlights."),
    ]),
    ("seo", "Search engines (SEO)", [
        _S("site_title", "Website title", help="Shown in Google and browser tabs. Leave empty to use the institute name.", max=70),
        _S("meta_description", "Website description", "textarea", help="One or two sentences, up to 160 characters.", max=160),
        _S("keywords", "Keywords", help="Comma separated, e.g. coaching, NEET, JEE, Pune", max=200),
        _S("og_image", "Picture for sharing", "image", help="Shown when the link is shared on WhatsApp or Facebook."),
        _S("ga_id", "Google Analytics ID", "ga", help="Looks like G-ABC123XYZ. Leave empty for none.", max=30),
    ]),
    ("footer", "Footer", [
        _S("footer_text", "Short text in the footer", "textarea", max=300),
        _S("copyright", "Copyright line", help="Leave empty to use the institute name.", max=120),
    ]),
]
SETTING_BY_NAME = {s["name"]: s for _, _, items in SETTING_GROUPS for s in items}


_CACHE_LOCK = threading.Lock()
_SITE_CACHE = {}
_CACHE_TTL = 60


def invalidate_cache():
    with _CACHE_LOCK:
        _SITE_CACHE.clear()
    try:
        from app.services import ai_service
        ai_service.invalidate_cache("site_knowledge")
    except Exception:
        pass


def _cached(key, fn):
    if current_app.testing:
        return fn()
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _SITE_CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    val = fn()
    with _CACHE_LOCK:
        _SITE_CACHE[key] = (now, val)
    return val


def institute_summary():
    """Cached (name, logo) tuple for the global navbar/title."""
    def _load():
        inst = _institute()
        return (inst.name if inst else "EduManage", inst.logo if inst else None)
    return _cached("inst_summary", _load)


def _institute():
    return Institute.query.first()


def get_settings():
    """All website settings as {name: text}, with sensible defaults filled in from the institute record."""
    rows = {r.key[5:]: (r.value or "") for r in InstituteSetting.query.filter(InstituteSetting.key.like("site.%")).all()}
    inst = _institute()
    name = inst.name if inst else "Our Institute"
    defaults = {s["name"]: s["default"] for s in SETTING_BY_NAME.values()}
    defaults.update({
        "hero_title": f"Welcome to {name}",
        "hero_subtitle": (inst.tagline if inst and inst.tagline else "Quality coaching for school and competitive exams."),
        "phone": inst.phone if inst and inst.phone else "", "email": inst.email if inst and inst.email else "",
        "address": inst.address if inst and inst.address else "",
    })
    out = dict(defaults)
    for k, v in rows.items():
        if v != "" or SETTING_BY_NAME.get(k, {}).get("kind") == "bool":
            out[k] = v
    return out


def _clean_setting(spec, raw):
    kind, v = spec["kind"], (raw or "").strip()
    if kind == "bool":
        return "1" if raw in ("1", "on", "true", "True") else "0"
    if not v:
        return ""
    if len(v) > (60000 if kind == "rich" else spec["max"] * (4 if kind == "map" else 1)):
        raise ValueError(f"{spec['label']} is too long.")
    if kind == "rich":
        return clean_html(v)
    if kind == "url":
        ok = safe_url(v, {"http", "https"})
        if not ok:
            raise ValueError(f"{spec['label']} must be a full address starting with https://")
        return ok
    if kind == "color":
        if not HEX_RE.match(v):
            raise ValueError(f"{spec['label']} must be a colour like #0e7c7b.")
        return v.lower()
    if kind == "phone":
        if not PHONE_RE.match(v):
            raise ValueError(f"{spec['label']} may only have digits, + - ( ) and spaces.")
        return v
    if kind == "email":
        if not EMAIL_RE.match(v):
            raise ValueError(f"{spec['label']} does not look like an email address.")
        return v
    if kind == "map":
        m = re.search(r'src\s*=\s*["\']([^"\']+)["\']', v)
        url = (m.group(1) if m else v).replace("&amp;", "&")
        if not MAP_RE.match(url):
            raise ValueError("Paste the embed code from Google Maps (Share -> Embed a map).")
        return url
    if kind == "ga":
        if not GA_RE.match(v):
            raise ValueError("The Google Analytics ID looks like G-ABC123XYZ.")
        return v
    return v[: spec["max"]]


def _set_setting(name, value):
    row = InstituteSetting.query.filter_by(key=f"site.{name}").first()
    if row is None:
        row = InstituteSetting(key=f"site.{name}")
        db.session.add(row)
    row.value = value


def save_settings(form, files, user):
    """Validate everything first, then save. Nothing is saved if anything is wrong."""
    current = get_settings()
    new, replaced = {}, []
    saved_now = []
    try:
        for spec in SETTING_BY_NAME.values():
            name = spec["name"]
            if spec["kind"] == "image":
                f = files.get(name)
                if has_file(f):
                    new[name] = save_site_image(f)
                    saved_now.append(new[name])
                    replaced.append(current.get(name))
                elif form.get(f"remove_{name}"):
                    new[name] = ""
                    replaced.append(current.get(name))
                continue
            if name in form or spec["kind"] == "bool":
                new[name] = _clean_setting(spec, form.get(name))
        for name, value in new.items():
            _set_setting(name, value)
        log_action("site_settings", "site", 0, "Website settings saved", user=user)
        db.session.commit()
        invalidate_cache()
    except Exception:
        db.session.rollback()
        for fn in saved_now:
            delete_site_image(fn)
        raise
    for fn in replaced:
        delete_site_image(fn)


# ---------------------------------------------------------------- site context for public pages
def _darker(hex_color, factor=0.78):
    r, g_, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % (int(r * factor), int(g_ * factor), int(b * factor))


def _digits(text):
    return re.sub(r"\D", "", text or "")


def abs_url(path):
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if not base:
        base = request.host_url.rstrip("/")
    return base + (path if path.startswith("/") else "/" + path)


def posts_count():
    return SitePost.query.filter(SitePost.published.is_(True), SitePost.published_on <= today()).count()


def _counts():
    return {
        "courses": WebCourse.query.filter_by(published=True).count(),
        "faculty": WebFaculty.query.filter_by(published=True).count(),
        "achievers": Achiever.query.filter_by(published=True).count(),
        "testimonials": Testimonial.query.filter_by(published=True).count(),
        "gallery": GalleryAlbum.query.filter(GalleryAlbum.published.is_(True), GalleryAlbum.photos.any()).count(),
        "news": posts_count(),
        "faqs": Faq.query.filter_by(published=True).count(),
    }


def site_ctx():
    """Everything the public pages need, built once per request (and cached briefly across requests)."""
    env = request.environ if has_request_context() else None
    if env is not None and "edu.site_ctx" in env:                # kept per request (not in `g`, which tests keep alive)
        return env["edu.site_ctx"]

    def _build():
        s = get_settings()
        inst = _institute()
        inst_safe = SimpleNamespace(
            name=inst.name, logo=inst.logo, tagline=inst.tagline,
            phone=inst.phone, email=inst.email, address=inst.address,
        ) if inst else None
        name = inst.name if inst else "Our Institute"
        flag = lambda key: s.get(key, "1") == "1"
        has = _counts()
        show = {k: has[k] > 0 and flag(f"show_{k}") for k in ("courses", "faculty", "achievers", "testimonials", "gallery", "news", "faqs")}
        menu = [("Home", "/", "home"), ("About", "/about", "about")]
        for key, label, path in (("courses", "Courses", "/courses"), ("faculty", "Faculty", "/faculty"),
                                 ("achievers", "Results", "/results"), ("testimonials", "Reviews", "/reviews"),
                                 ("gallery", "Gallery", "/gallery"), ("news", "News", "/news")):
            if has[key] > 0 and flag(f"show_{key}"):
                menu.append((label, path, key))
        menu.append(("Contact", "/contact", "contact"))
        page_menu = [(p.title, f"/p/{p.slug}", p.slug) for p in
                     SitePage.query.filter_by(published=True, show_in_menu=True).order_by(SitePage.menu_order, SitePage.id).all()]
        geos = {gz.branch_id: gz for gz in BranchGeo.query.all()}
        branches = []
        for b in Branch.query.filter_by(is_active=True).order_by(Branch.is_main.desc(), Branch.name).all():
            address = ", ".join(x for x in [b.address, b.city, b.state, b.pincode] if x)
            gz = geos.get(b.id)
            if gz:
                directions = f"https://www.google.com/maps/dir/?api=1&destination={gz.latitude},{gz.longitude}"
            elif address:
                directions = f"https://www.google.com/maps/search/?api=1&query={quote(f'{b.name} {address}')}"
            else:
                directions = None
            branches.append({"id": b.id, "name": b.name, "address": address, "phone": b.phone, "email": b.email,
                             "city": b.city, "directions": directions})
        phone = s["phone"]
        wa = _digits(s.get("whatsapp"))
        social = [(label, s[key]) for key, label in (("facebook", "Facebook"), ("instagram", "Instagram"), ("youtube", "YouTube"),
                                                     ("twitter", "X"), ("linkedin", "LinkedIn")) if s.get(key)]
        if s.get("stats_auto") == "1":
            counts = [(Student.query.filter_by(status="active").count(), "Students"),
                      (Teacher.query.filter_by(status="active").count(), "Teachers"), (has["courses"], "Courses"),
                      (len(branches), "Branches")]
            stats = [(f"{n}+" if label in ("Students", "Teachers") else str(n), label) for n, label in counts if n > 0]
        else:
            stats = [(s[f"stat{i}_value"], s[f"stat{i}_label"]) for i in range(1, 5) if s.get(f"stat{i}_value")]
        return {
            "name": name, "inst": inst_safe, "s": s, "tagline": s.get("hero_subtitle") or (inst.tagline if inst else ""),
            "primary": s["primary_color"] if HEX_RE.match(s.get("primary_color", "")) else "#0e7c7b",
            "primary_dark": _darker(s["primary_color"] if HEX_RE.match(s.get("primary_color", "")) else "#0e7c7b"),
            "phone": phone, "phone_href": "tel:" + re.sub(r"[^\d+]", "", phone) if phone else None,
            "whatsapp_href": f"https://wa.me/{wa}" if wa else None, "email": s["email"], "address": s["address"],
            "hours": s.get("hours"), "map_embed": s.get("map_embed"), "social": social, "branches": branches, "has": has,
            "show": show, "menu": menu, "page_menu": page_menu, "stats": stats, "ga_id": s.get("ga_id"),
            "site_title": s.get("site_title") or name,
            "logo": url_for("media", folder="institute", filename=inst.logo) if inst and inst.logo else None,
            "hero_image": image_url(s.get("hero_image")), "og_image": image_url(s.get("og_image")),
            "footer_courses": [(c.title, f"/courses/{c.slug}") for c in published_courses()[:5]] if show["courses"] else [],
            "footer_pages": [(p.title, f"/p/{p.slug}") for p in
                             SitePage.query.filter_by(published=True, show_in_menu=False).order_by(SitePage.menu_order, SitePage.id).limit(6).all()],
            "reviews": rating_summary(),
        }

    ctx = _cached(f"site_ctx:{today().isoformat()}", _build)
    if env is not None:
        env["edu.site_ctx"] = ctx
    return ctx


# ---------------------------------------------------------------- public queries
def posts(category=None, limit=None):
    q = SitePost.query.filter(SitePost.published.is_(True), SitePost.published_on <= today())
    if category:
        q = q.filter(SitePost.category == category)
    q = q.order_by(SitePost.pinned.desc(), SitePost.published_on.desc(), SitePost.id.desc())
    return q.limit(limit).all() if limit else q.all()


def published_albums():
    return (GalleryAlbum.query.options(selectinload(GalleryAlbum.photos))
            .filter(GalleryAlbum.published.is_(True), GalleryAlbum.photos.any())
            .order_by(GalleryAlbum.sort_order, GalleryAlbum.id.desc()).all())


def published_courses(featured=False):
    q = WebCourse.query.filter_by(published=True)
    if featured:
        q = q.filter_by(featured=True)
    return q.order_by(WebCourse.featured.desc(), WebCourse.sort_order, WebCourse.id).all()


def published_rows(model, limit=None):
    q = model.query.filter_by(published=True).order_by(model.sort_order, model.id)
    return q.limit(limit).all() if limit else q.all()


def achievers(featured_first=True):
    return (Achiever.query.filter_by(published=True)
            .order_by(Achiever.featured.desc(), Achiever.sort_order, Achiever.id).all())


def published_reviews(limit=None):
    q = Testimonial.query.filter_by(published=True).order_by(Testimonial.sort_order.asc(), Testimonial.id.desc())
    return q.limit(limit).all() if limit else q.all()


def rating_summary():
    """Aggregate live ratings out of 5 across all published reviews."""
    rows = Testimonial.query.filter_by(published=True).with_entities(Testimonial.rating).all()
    total = len(rows)
    counts = {s: 0 for s in range(1, 6)}
    total_score = 0
    for (r,) in rows:
        stars = min(5, max(1, int(r or 5)))
        counts[stars] += 1
        total_score += stars
    avg = round(total_score / total, 1) if total else 0.0
    dist = [(s, counts[s], round(counts[s] * 100 / total) if total else 0) for s in range(5, 0, -1)]
    return {"count": total, "avg": avg, "dist": dist}


def portal_default_role(user):
    role = user.role.name if user and user.role else ""
    if role == "student":
        st = Student.query.filter_by(user_id=user.id).first()
        return f"Student · {st.class_name}" if st and st.class_name else "Student"
    if role == "parent":
        p = Parent.query.filter_by(user_id=user.id).first()
        cls = next((l.student.class_name for l in p.links if l.student and l.student.class_name), None) if p else None
        return f"Parent of {cls} student" if cls else "Parent"
    return "Verified member"


def _validate_review_fields(form, require_name=True):
    raw_rating = (form.get("rating") or "").strip()
    try:
        rating = int(raw_rating)
    except ValueError:
        raise ValueError("Please choose a rating between 1 and 5 stars.")
    if rating < 1 or rating > 5:
        raise ValueError("Please choose a rating between 1 and 5 stars.")
    text = (form.get("text") or "").strip()
    if not text:
        raise ValueError("Please write a short review before submitting.")
    if len(text) > 600:
        raise ValueError("Review is too long (maximum 600 characters).")
    name = (form.get("name") or "").strip()[:100]
    if require_name and not name:
        raise ValueError("Please enter your name.")
    role_text = (form.get("role_text") or "").strip()[:100]
    return name, role_text, rating, text


def submit_portal_review(user, form):
    """Create or update a verified student/parent review (live right away unless hidden by admin)."""
    _, role_text, rating, text = _validate_review_fields(form, require_name=False)
    role_final = role_text or portal_default_role(user)
    row = Testimonial.query.filter_by(user_id=user.id).first()
    created = row is None
    if row is None:
        row = Testimonial(
            user_id=user.id, source=user.role.name, name=(user.full_name or "Student")[:100],
            role_text=role_final, rating=rating, text=text, sort_order=0, published=True,
        )
        db.session.add(row)
    else:
        row.name = (user.full_name or row.name)[:100]
        row.role_text = role_final
        row.rating = rating
        row.text = text
        row.source = user.role.name
    db.session.flush()
    log_action("review_submit", "site_testimonials", row.id, f"{rating}/5 by {row.name} ({row.source})", user=user)
    db.session.commit()
    invalidate_cache()
    return row, created


def delete_own_review(user):
    row = Testimonial.query.filter_by(user_id=user.id).first()
    if not row:
        return False
    log_action("review_delete_own", "site_testimonials", row.id, row.name, user=user)
    db.session.delete(row)
    db.session.commit()
    invalidate_cache()
    return True


def submit_public_review(form, user=None):
    """Public website submission: verified portal users go through portal flow; visitors go to CMS pending queue."""
    if user is not None and getattr(user, "is_authenticated", False) and user.role and user.role.name in ("student", "parent"):
        row, _ = submit_portal_review(user, form)
        return row, bool(row.published)
    name, role_text, rating, text = _validate_review_fields(form, require_name=True)
    row = Testimonial(
        source="website", name=name, role_text=role_text or "Parent / Student",
        rating=rating, text=text, sort_order=0, published=False,
    )
    db.session.add(row)
    db.session.flush()
    log_action("review_public", "site_testimonials", row.id, f"{rating}/5 pending ({name})",
               user=user if getattr(user, "is_authenticated", False) else None)
    db.session.commit()
    invalidate_cache()
    return row, False


# ---------------------------------------------------------------- SEO helpers
def organization_jsonld(ctx):
    data = {"@context": "https://schema.org", "@type": "EducationalOrganization", "name": ctx["name"], "url": abs_url("/")}
    if ctx["logo"]:
        data["logo"] = abs_url(ctx["logo"])
    if ctx["tagline"]:
        data["description"] = ctx["tagline"]
    if ctx["phone"]:
        data["telephone"] = ctx["phone"]
    if ctx["email"]:
        data["email"] = ctx["email"]
    if ctx["address"]:
        data["address"] = {"@type": "PostalAddress", "streetAddress": ctx["address"]}
    if ctx["social"]:
        data["sameAs"] = [u for _, u in ctx["social"]]
    return data


def course_jsonld(course, ctx):
    return {"@context": "https://schema.org", "@type": "Course", "name": course.title,
            "description": course.tagline or text_of(course.description, 200) or course.title,
            "provider": {"@type": "EducationalOrganization", "name": ctx["name"], "url": abs_url("/")}}


def sitemap_entries():
    """[(path, last-modified date or None)] for every public page that should be found by Google."""
    ctx = site_ctx()
    out = [("/", None), ("/about", None), ("/contact", None), ("/enquire/", None)]
    if ctx["has"]["courses"] and ctx["show"]["courses"]:
        out.append(("/courses", None))
        out += [(f"/courses/{c.slug}", c.updated_at.date()) for c in published_courses()]
    for key, path in (("faculty", "/faculty"), ("achievers", "/results"), ("testimonials", "/reviews"), ("faqs", "/faq")):
        if ctx["has"][key] and ctx["show"][key]:
            out.append((path, None))
    if ctx["show"]["gallery"]:
        out.append(("/gallery", None))
        out += [(f"/gallery/{a.slug}", a.updated_at.date()) for a in published_albums()]
    if ctx["show"]["news"]:
        out.append(("/news", None))
        out += [(f"/news/{p.slug}", p.updated_at.date()) for p in posts()]
    out += [(f"/p/{p.slug}", p.updated_at.date()) for p in SitePage.query.filter_by(published=True).order_by(SitePage.id).all()]
    return out


# ---------------------------------------------------------------- CMS: what can be edited
def F(name, label, kind="text", required=False, max=None, help="", choices=None, default=None, min=None, maxn=None):
    return {"name": name, "label": label, "kind": kind, "required": required, "max": max, "help": help, "choices": choices,
            "default": default, "min": min, "maxn": maxn}


PUBLISHED = F("published", "Show on the website", "bool", default=True)
SORT = F("sort_order", "Order (smaller comes first)", "int", default=0, min=0, maxn=9999)

ENTITIES = {
    "pages": {"model": SitePage, "label": "Page", "plural": "Pages", "icon": "bi-file-earmark-text", "title": "title",
              "path": lambda o: f"/p/{o.slug}", "order": lambda m: (m.menu_order, m.id), "slug": True,
              "help": "Your own pages: fee structure, admission process, privacy policy and so on.",
              "list": [("title", "Title", "text"), ("slug", "Address", "slug"), ("show_in_menu", "In menu", "bool"),
                       ("published", "Live", "bool")],
              "fields": [F("title", "Title", required=True, max=150), F("slug", "Page address", "slug", max=60,
                                                                     help="Letters, numbers and dashes. Empty = made from the title."),
                         F("body", "Content", "rich"), F("meta_description", "Short description for Google", max=200),
                         F("show_in_menu", "Show in the top menu", "bool"), F("menu_order", "Menu order", "int", default=0, min=0, maxn=999),
                         PUBLISHED]},
    "news": {"model": SitePost, "label": "Post", "plural": "News and events", "icon": "bi-megaphone", "title": "title",
             "path": lambda o: f"/news/{o.slug}", "order": lambda m: (m.published_on.desc(), m.id.desc()), "slug": True,
             "help": "News, events and achievements. A post with a future date appears on that day.",
             "list": [("title", "Title", "text"), ("category_label", "Type", "text"), ("published_on", "Date", "date"),
                      ("published", "Live", "bool")],
             "fields": [F("title", "Title", required=True, max=150), F("slug", "Page address", "slug", max=60),
                        F("category", "Type", "select", choices=NEWS_CATEGORIES, default="news"),
                        F("summary", "Short summary", "textarea", max=300), F("cover", "Picture", "image"),
                        F("body", "Full story", "rich"), F("event_date", "Event date (for events)", "date"),
                        F("published_on", "Show from", "date", required=True), F("pinned", "Keep at the top", "bool"), PUBLISHED]},
    "courses": {"model": WebCourse, "label": "Course", "plural": "Courses", "icon": "bi-mortarboard", "title": "title",
                "path": lambda o: f"/courses/{o.slug}", "order": lambda m: (m.sort_order, m.id), "slug": True,
                "help": "The courses visitors see. Each gets its own page with an Enquire button.",
                "list": [("title", "Course", "text"), ("audience", "For", "text"), ("featured", "Home page", "bool"),
                         ("published", "Live", "bool")],
                "fields": [F("title", "Course name", required=True, max=120), F("slug", "Page address", "slug", max=60),
                           F("tagline", "One-line description", max=200), F("badge", "Small label", max=40, help="e.g. New batch"),
                           F("audience", "Who it is for", max=80, help="e.g. Class 9 and 10"), F("duration", "Duration", max=60),
                           F("fee_text", "Fee (shown as typed)", max=60, help="e.g. From Rs 1,500 a month, or leave empty"),
                           F("image", "Picture", "image"), F("description", "About the course", "rich"),
                           F("highlights", "Highlights (one per line)", "lines"), F("syllabus", "Topics covered (one per line)", "lines"),
                           F("featured", "Show on the home page", "bool"), SORT, PUBLISHED]},
    "faculty": {"model": WebFaculty, "label": "Teacher", "plural": "Faculty", "icon": "bi-person-workspace", "title": "name",
                "path": None, "order": lambda m: (m.sort_order, m.id), "slug": False,
                "help": "Teachers shown on the website (you choose who and what to say).",
                "list": [("name", "Name", "text"), ("role_title", "Subject", "text"), ("photo", "Photo", "image"),
                         ("published", "Live", "bool")],
                "fields": [F("name", "Name", required=True, max=100), F("role_title", "Subject or title", max=120),
                           F("qualification", "Qualification", max=150), F("experience", "Experience", max=60, help="e.g. 12 years"),
                           F("photo", "Photo", "image"), F("bio", "About", "textarea", max=600), SORT, PUBLISHED]},
    "achievers": {"model": Achiever, "label": "Result", "plural": "Results and toppers", "icon": "bi-trophy", "title": "name",
                  "path": None, "order": lambda m: (m.sort_order, m.id), "slug": False,
                  "help": "Toppers and proud results. Only add a result with the student's or parent's permission.",
                  "list": [("name", "Name", "text"), ("headline", "Result", "text"), ("year", "Year", "text"),
                           ("featured", "Home page", "bool"), ("published", "Live", "bool")],
                  "fields": [F("name", "Student name", required=True, max=100),
                             F("headline", "Result", max=150, help="e.g. AIR 245 in NEET, or 98.4% in Class 10"),
                             F("detail", "More detail", max=200), F("year", "Year", max=10), F("course_name", "Course", max=80),
                             F("photo", "Photo", "image"), F("featured", "Show on the home page", "bool"), SORT, PUBLISHED]},
    "testimonials": {"model": Testimonial, "label": "Review", "plural": "Reviews & testimonials", "icon": "bi-chat-quote",
                     "title": "name", "path": lambda o: "/reviews", "order": lambda m: (m.published.asc(), m.sort_order, m.id.desc()), "slug": False,
                     "help": "Reviews from parents, students, and website visitors. Approve pending reviews to show them live.",
                     "list": [("name", "Name", "text"), ("role_text", "Who", "text"), ("rating", "Rating", "rating"),
                              ("source_label", "From", "text"), ("published", "Status", "review_status")],
                     "fields": [F("name", "Name", required=True, max=100), F("role_text", "Who they are", max=100,
                                                                              help="e.g. Parent of a Class 10 student"),
                                F("text", "Review", "textarea", required=True, max=600),
                                F("rating", "Rating (1 to 5)", "int", default=5, min=1, maxn=5), F("photo", "Photo", "image"),
                                SORT, PUBLISHED]},
    "faqs": {"model": Faq, "label": "Question", "plural": "FAQs", "icon": "bi-question-circle", "title": "question",
             "path": None, "order": lambda m: (m.sort_order, m.id), "slug": False,
             "help": "Questions parents ask again and again.",
             "list": [("question", "Question", "text"), ("published", "Live", "bool")],
             "fields": [F("question", "Question", required=True, max=250), F("answer", "Answer", "textarea", required=True, max=1500),
                        SORT, PUBLISHED]},
    "albums": {"model": GalleryAlbum, "label": "Album", "plural": "Gallery", "icon": "bi-images", "title": "title",
               "path": lambda o: f"/gallery/{o.slug}", "order": lambda m: (m.sort_order, m.id.desc()), "slug": True,
               "help": "Photo albums. Create the album, then add photos to it.",
               "list": [("title", "Album", "text"), ("photo_count", "Photos", "text"), ("published", "Live", "bool")],
               "fields": [F("title", "Album name", required=True, max=120), F("slug", "Page address", "slug", max=60),
                          F("description", "Description", "textarea", max=300), F("event_date", "Date", "date"), SORT, PUBLISHED]},
}


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60].strip("-")


def entity_defaults(ent):
    out = {}
    for f in ent["fields"]:
        if f["kind"] == "bool":
            out[f["name"]] = bool(f["default"])
        elif f["default"] is not None:
            out[f["name"]] = f["default"]
    if "published_on" in {f["name"] for f in ent["fields"]}:
        out["published_on"] = today()
    return out


def _unique_slug(model, slug, obj):
    q = model.query.filter(model.slug == slug)
    if obj is not None:
        q = q.filter(model.id != obj.id)
    return q.first() is None


def _clean_field(ent, f, form, obj):
    kind, name, label = f["kind"], f["name"], f["label"]
    raw = form.get(name)
    if kind == "bool":
        return form.get(name) in ("1", "on", "true", "True")
    v = (raw or "").strip() if not isinstance(raw, list) else ""
    if kind == "rich":
        v = clean_html(raw or "")
        if f["required"] and not text_of(v):
            raise ValueError(f"{label} is required.")
        return v or None
    if kind == "lines":
        items = [re.sub(r"\s+", " ", x).strip() for x in (raw or "").splitlines()]
        items = [x for x in items if x]
        if len(items) > 15 or any(len(x) > 120 for x in items):
            raise ValueError(f"{label}: up to 15 lines, each up to 120 characters.")
        return "\n".join(items) or None
    if kind == "int":
        if v == "":
            if f["required"]:
                raise ValueError(f"{label} is required.")
            return f["default"] if f["default"] is not None else 0
        try:
            n = int(v)
        except ValueError:
            raise ValueError(f"{label} must be a whole number.")
        if (f["min"] is not None and n < f["min"]) or (f["maxn"] is not None and n > f["maxn"]):
            raise ValueError(f"{label} must be between {f['min']} and {f['maxn']}.")
        return n
    if kind == "date":
        if not v:
            if f["required"]:
                raise ValueError(f"{label} is required.")
            return None
        try:
            return date.fromisoformat(v)
        except ValueError:
            raise ValueError(f"{label} is not a valid date.")
    if kind == "select":
        if v not in dict(f["choices"]):
            raise ValueError(f"Choose a value for {label}.")
        return v
    if kind == "slug":
        slug = slugify(v) if v else slugify(form.get(ent["title"]))
        if not slug:
            raise ValueError("Give the page a title or an address.")
        if not SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
            raise ValueError("The page address may only have lowercase letters, numbers and dashes.")
        if not _unique_slug(ent["model"], slug, obj):
            raise ValueError(f"The address “{slug}” is already used. Choose another.")
        return slug
    # text / textarea
    limit = f["max"] or (2000 if kind == "textarea" else 200)
    if f["required"] and not v:
        raise ValueError(f"{label} is required.")
    if len(v) > limit:
        raise ValueError(f"{label} is too long (maximum {limit} characters).")
    return v or None


def save_entity(key, form, files, user, obj=None):
    """Create or update one item from a submitted form. All or nothing. Returns the saved object."""
    ent = ENTITIES[key]
    values, saved_now, to_delete = {}, [], []
    try:
        for f in ent["fields"]:
            if f["kind"] == "image":
                upload = files.get(f["name"])
                old = getattr(obj, f["name"], None) if obj is not None else None
                if has_file(upload):
                    values[f["name"]] = save_site_image(upload)
                    saved_now.append(values[f["name"]])
                    to_delete.append(old)
                elif form.get(f"remove_{f['name']}"):
                    values[f["name"]] = None
                    to_delete.append(old)
                continue
            values[f["name"]] = _clean_field(ent, f, form, obj)
        if obj is None:
            obj = ent["model"](**values)
            db.session.add(obj)
        else:
            for k, v in values.items():
                setattr(obj, k, v)
        db.session.flush()
        log_action("cms_save", f"site_{key}", obj.id, str(getattr(obj, ent["title"]))[:80], user=user)
        db.session.commit()
        invalidate_cache()
    except Exception:
        db.session.rollback()
        for fn in saved_now:
            delete_site_image(fn)
        raise
    for fn in to_delete:
        delete_site_image(fn)
    return obj


def entity_files(obj):
    files = [getattr(obj, n, None) for n in ("image", "photo", "cover")]
    if isinstance(obj, GalleryAlbum):
        files += [p.filename for p in obj.photos]
    return [f for f in files if f]


def delete_entity(key, obj, user):
    ent = ENTITIES[key]
    files = entity_files(obj)
    log_action("cms_delete", f"site_{key}", obj.id, str(getattr(obj, ent["title"]))[:80], user=user)
    db.session.delete(obj)
    db.session.commit()
    invalidate_cache()
    for fn in files:
        delete_site_image(fn)


def toggle_published(obj, user):
    obj.published = not obj.published
    log_action("cms_publish" if obj.published else "cms_unpublish", "site", obj.id, "", user=user)
    db.session.commit()
    invalidate_cache()
    return obj.published


def list_entities(key):
    ent = ENTITIES[key]
    return ent["model"].query.order_by(*ent["order"](ent["model"])).all()


# ---------------------------------------------------------------- gallery photos
def _read_and_validate_site_bytes(file_storage):
    name = (file_storage.filename or "").lower()
    if "." not in name or name.rsplit(".", 1)[1] not in IMAGE_EXTS:
        raise ValueError("Upload a PNG, JPG or WEBP picture.")
    file_storage.stream.seek(0)
    raw_in = file_storage.stream.read(MAX_IMAGE_BYTES + 1)
    if not raw_in:
        raise ValueError("The picture is empty.")
    if len(raw_in) > MAX_IMAGE_BYTES:
        raise ValueError(f"The picture is too large. Maximum size is {MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    return raw_in


def _process_site_photo_worker(app, raw_in, max_px=1600):
    from app.utils.file_upload import store_upload_remote_or_local
    ext, raw = _compress_site_bytes(raw_in, max_px=max_px, target_kb=200)
    filename = f"{uuid.uuid4().hex}.{ext}"
    with app.app_context():
        uploaded_ok = store_upload_remote_or_local(SITE_FOLDER, filename, raw)
    return filename, raw, uploaded_ok


def add_photos(album, files, user, max_files=30, max_total=300):
    """Upload several photos to an album concurrently. All or nothing."""
    from app.utils.file_upload import _store_upload_blob
    files = [f for f in files if has_file(f)]
    if not files:
        raise ValueError("Choose at least one picture.")
    if len(files) > max_files:
        raise ValueError(f"Upload at most {max_files} pictures at a time.")
    if len(album.photos) + len(files) > max_total:
        raise ValueError(f"An album can hold {max_total} pictures.")
    payloads = [_read_and_validate_site_bytes(f) for f in files]
    saved, futures = [], []
    app = current_app._get_current_object()
    try:
        if len(payloads) == 1:
            processed = [_process_site_photo_worker(app, payloads[0])]
        else:
            workers = min(6, len(payloads))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gallery-up") as pool:
                futures = [pool.submit(_process_site_photo_worker, app, b) for b in payloads]
                processed = [f.result() for f in futures]
        for fn, raw, uploaded_ok in processed:
            saved.append(fn)
            if not uploaded_ok:
                _store_upload_blob(SITE_FOLDER, fn, raw)
        start = (max((p.sort_order for p in album.photos), default=0)) + 1
        db.session.add_all([
            GalleryPhoto(album_id=album.id, filename=fn, sort_order=start + i)
            for i, fn in enumerate(saved)
        ])
        log_action("cms_photos", "site_albums", album.id, f"{len(saved)} photo(s) added to {album.title}", user=user)
        db.session.commit()
        invalidate_cache()
    except Exception:
        db.session.rollback()
        for f in futures:
            if f.done() and not f.cancelled() and f.exception() is None:
                fn, _, _ = f.result()
                if fn not in saved:
                    saved.append(fn)
        for fn in saved:
            delete_site_image(fn)
        raise
    return len(saved)


def delete_photo(photo, user):
    fn, album = photo.filename, photo.album
    if album.cover == fn:
        album.cover = None
    log_action("cms_photo_delete", "site_albums", album.id, album.title, user=user)
    db.session.delete(photo)
    db.session.commit()
    invalidate_cache()
    delete_site_image(fn)


def set_cover(photo, user):
    photo.album.cover = photo.filename
    log_action("cms_cover", "site_albums", photo.album.id, photo.album.title, user=user)
    db.session.commit()
    invalidate_cache()


# ---------------------------------------------------------------- sample content
def load_sample(user):
    """Fill the website with realistic example content so it looks complete. Marked as sample so it can be removed."""
    made = 0
    inst = _institute()
    name = inst.name if inst else "our institute"

    def add(model, slug=None, **kw):
        nonlocal made
        if slug and model.query.filter_by(slug=slug).first():
            return
        db.session.add(model(is_sample=True, **({"slug": slug} if slug else {}), **kw))
        made += 1

    add(SitePage, "privacy-policy", title="Privacy policy", published=True, show_in_menu=False, menu_order=90,
        meta_description="How we look after your information.",
        body="<p>We respect your privacy. We collect your name, phone number and the class you are interested in only to answer your "
             "enquiry and to run your child's classes. We never sell your information.</p><h3>Photos and results</h3><p>We show a "
             "student's name, photo or result on this website only with the permission of the student and parent.</p>"
             "<h3>Contact</h3><p>Questions about your information? Please contact us using the details on the Contact page.</p>")
    add(SitePage, "terms", title="Terms and conditions", published=True, show_in_menu=False, menu_order=91,
        meta_description="The rules for admission, fees and classes.",
        body="<p>Admission is confirmed after the form is complete and the first fee instalment is paid. Fees once paid are refunded "
             "as per the institute's refund policy. Regular attendance and respect for teachers and classmates are expected.</p>")
    add(SitePage, "admission-process", title="Admission process", published=True, show_in_menu=True, menu_order=10,
        meta_description="How to join, step by step.",
        body="<h3>How to join</h3><ol><li>Send an enquiry or visit us.</li><li>Meet the teacher and attend a demo class.</li>"
             "<li>Fill the admission form with the documents.</li><li>Pay the first instalment and receive your ID card.</li></ol>")
    add(WebCourse, "foundation-class-8-10", title="Foundation (Class 8 to 10)", tagline="Strong basics in Maths, Science and English",
        badge="New batch", audience="Class 8, 9 and 10", duration="1 academic year", fee_text="", featured=True, sort_order=1,
        description="<p>Small batches, weekly tests and doubt-clearing in every class. We build concepts first, so exams become easy.</p>",
        highlights="Small batches of 20 students\nWeekly test and feedback\nDoubt-clearing every day\nMonthly parent meeting",
        syllabus="Mathematics\nScience\nEnglish\nSocial Science")
    add(WebCourse, "jee-neet-foundation", title="JEE / NEET Foundation", tagline="Start early, score higher", audience="Class 11 and 12",
        duration="2 years", featured=True, sort_order=2,
        description="<p>A complete plan for Physics, Chemistry and Maths or Biology with a test series and personal mentoring.</p>",
        highlights="Concept-first teaching\nTest series with analysis\nPersonal mentor for every student\nStudy material included",
        syllabus="Physics\nChemistry\nMathematics\nBiology")
    add(WebCourse, "board-exam-crash-course", title="Board exam crash course", tagline="Revise smart before the boards", audience="Class 10 and 12",
        duration="3 months", featured=False, sort_order=3,
        description="<p>Chapter-wise revision, previous-year papers and model tests in the weeks before the board exams.</p>",
        highlights="Revision of every chapter\nPrevious-year papers\nModel tests\nLast-week doubt sessions")
    add(WebCourse, "spoken-english", title="Spoken English", tagline="Speak with confidence", audience="Everyone", duration="3 months",
        featured=False, sort_order=4, description="<p>Daily speaking practice, vocabulary and presentation skills.</p>",
        highlights="Daily speaking practice\nSmall groups\nConfidence building")
    if Faq.query.filter_by(is_sample=True).count() == 0:
        for i, (q, a) in enumerate([
                ("How do I take admission?", "Send an enquiry or visit us. After a demo class you fill the admission form and pay the first instalment."),
                ("Can my child attend a demo class?", "Yes. Please call us or send an enquiry and we will fix a time."),
                ("How many students are in a batch?", "Batches are kept small so every student gets personal attention."),
                ("How can I pay the fees?", "You can pay in cash, by UPI or by bank transfer at the office. You get a receipt every time."),
                ("Will I know how my child is doing?", "Yes. You see attendance, homework and results on the parent app, and we hold regular parent meetings."),
                ("Are there classes on Sunday?", "Please ask at the office for the timetable of the batch you are interested in.")]):
            add(Faq, question=q, answer=a, sort_order=i)
    if Testimonial.query.filter_by(is_sample=True).count() == 0:
        for i, (n, r, t) in enumerate([
                ("A. Sharma", "Parent of a Class 10 student", "The teachers explain patiently and I get an update on my phone every day. My daughter's marks improved in three months."),
                ("R. Khan", "Class 12 student", "The weekly tests helped me find my weak chapters. The doubt-clearing sessions are very useful."),
                ("S. Patil", "Parent of a Class 8 student", "Small batches and caring teachers. My son now enjoys Maths.")]):
            add(Testimonial, name=n, role_text=r, text=t, rating=5, sort_order=i)
    if Achiever.query.filter_by(is_sample=True).count() == 0:
        for i, (n, h, y, c) in enumerate([("Sample Student 1", "98.2% in Class 10 Board", "2026", "Foundation"),
                                          ("Sample Student 2", "AIR 1,240 in JEE Main", "2026", "JEE Foundation"),
                                          ("Sample Student 3", "96% in Class 12 Board", "2026", "Board crash course")]):
            add(Achiever, name=n, headline=h, year=y, course_name=c, featured=True, sort_order=i)
    if WebFaculty.query.filter_by(is_sample=True).count() == 0:
        for i, (n, r, q, e) in enumerate([("Sample Teacher 1", "Mathematics", "M.Sc. Mathematics, B.Ed.", "12 years"),
                                          ("Sample Teacher 2", "Physics", "M.Sc. Physics", "9 years"),
                                          ("Sample Teacher 3", "English", "M.A. English, B.Ed.", "8 years")]):
            add(WebFaculty, name=n, role_title=r, qualification=q, experience=e, sort_order=i,
                bio="Replace this sample with your teacher's real details and photo.")
    add(SitePost, "welcome-new-batches", title="New batches start this month", category="notice", published_on=today(), pinned=True,
        summary="Admissions are open for the new batches. Send an enquiry to reserve your seat.",
        body=f"<p>{name} is starting new batches this month. Seats are limited, so please send an enquiry or visit us.</p>")
    add(SitePost, "parent-teacher-meeting", title="Parent-teacher meeting", category="event", published_on=today(),
        summary="Meet the teachers and see your child's progress.",
        body="<p>We invite all parents to meet the teachers and discuss progress. Please check the notice board for your batch's time.</p>")
    sample_stats = (("stat1_value", "10+"), ("stat1_label", "Years of teaching"), ("stat2_value", "1000+"),
                    ("stat2_label", "Students taught"), ("stat3_value", "20+"), ("stat3_label", "Expert teachers"),
                    ("stat4_value", "95%"), ("stat4_label", "Parent satisfaction"))
    if not any(get_settings().get(k) for k, _ in sample_stats):          # never overwrite numbers the owner typed
        for key, val in sample_stats:
            _set_setting(key, val)
        _set_setting("sample_stats", "1")
    log_action("cms_sample", "site", 0, f"Sample content loaded ({made} items)", user=user)
    db.session.commit()
    invalidate_cache()
    return made


SAMPLE_MODELS = (SitePage, SitePost, WebCourse, WebFaculty, Achiever, Testimonial, Faq, GalleryAlbum)


def remove_sample(user):
    n = 0
    for model in SAMPLE_MODELS:
        for obj in model.query.filter_by(is_sample=True).all():
            files = entity_files(obj)
            db.session.delete(obj)
            n += 1
            for fn in files:
                delete_site_image(fn)
    flag = InstituteSetting.query.filter_by(key="site.sample_stats").first()
    if flag and flag.value == "1":                                      # the example numbers go too
        for key in ("stat1_value", "stat1_label", "stat2_value", "stat2_label", "stat3_value", "stat3_label",
                    "stat4_value", "stat4_label"):
            _set_setting(key, "")
        flag.value = "0"
    log_action("cms_sample_remove", "site", 0, f"{n} sample item(s) removed", user=user)
    db.session.commit()
    invalidate_cache()
    return n
