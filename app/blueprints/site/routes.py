"""The public website. No sign-in. Everything shown here comes from the CMS."""
import os
from datetime import date
from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for)
from flask_login import current_user
from extensions import db, limiter
from app.models import (SitePage, SitePost, WebCourse, WebFaculty, Achiever, Testimonial, Faq, GalleryAlbum, NEWS_CATEGORIES)
from app.services import site_service as svc
from app.utils.html_sanitize import text_of
from app.utils.site_icons import icon, SOCIAL_ICON

bp = Blueprint("site", __name__)
PER_PAGE = 9


class LazySite:
    """`site.name`, `site.s.phone` ... in templates. The database is only asked when a template really uses it, so admin
    pages (which never touch it) pay nothing."""
    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return svc.site_ctx()[name]
        except KeyError:
            raise AttributeError(name)

    def __getitem__(self, name):
        return svc.site_ctx()[name]


_SITE = LazySite()


@bp.app_context_processor
def inject():
    """Available to every template: the website and the public enquiry form use them."""
    return {"site": _SITE, "abs_url": svc.abs_url, "img": svc.image_url, "icon": icon, "SOCIAL_ICON": SOCIAL_ICON,
            "dash_url": dash_url, "now_year": svc.today().year}


def dash_url():
    """Where the signed-in person's panel is (None when nobody is signed in)."""
    from flask_login import current_user
    from app.utils.helpers import dashboard_endpoint
    return url_for(dashboard_endpoint(current_user)) if current_user.is_authenticated else None


@bp.app_template_filter("richtext")
def richtext(value):
    """Website text written in the CMS. It was cleaned when saved and is cleaned again here, so even a row changed
    directly in the database cannot put a script on the public pages."""
    from markupsafe import Markup
    from app.utils.html_sanitize import clean_html
    return Markup(clean_html(value or ""))


def render_home():
    show = svc.site_ctx()["show"]
    gallery_photos = []
    if show["gallery"]:
        for album in svc.published_albums()[:3]:
            gallery_photos += [(p, album) for p in album.photos[:3]]
    return render_template(
        "site/home.html",
        courses=svc.published_courses(featured=True)[:4] or svc.published_courses()[:4] if show["courses"] else [],
        achievers=svc.achievers()[:4] if show["achievers"] else [],
        faculty=svc.published_rows(WebFaculty, 4) if show["faculty"] else [],
        testimonials=svc.published_reviews(3) if show["testimonials"] else [],
        news=svc.posts(limit=3) if show["news"] else [],
        faqs=svc.published_rows(Faq, 5) if show["faqs"] else [],
        gallery_photos=gallery_photos[:8], jsonld=svc.organization_jsonld(svc.site_ctx()))


@bp.route("/about")
def about():
    return render_template("site/about.html", faculty=svc.published_rows(WebFaculty, 4), achievers=svc.achievers()[:3])


@bp.route("/courses")
def courses():
    return render_template("site/courses.html", courses=svc.published_courses())


@bp.route("/courses/<slug>")
def course(slug):
    c = WebCourse.query.filter_by(slug=slug, published=True).first_or_404()
    others = [x for x in svc.published_courses() if x.id != c.id][:3]
    return render_template("site/course.html", c=c, others=others, jsonld=svc.course_jsonld(c, svc.site_ctx()))


@bp.route("/faculty")
def faculty():
    return render_template("site/faculty.html", faculty=svc.published_rows(WebFaculty))


@bp.route("/results")
def results():
    return render_template("site/results.html", achievers=svc.achievers())


@bp.route("/gallery")
def gallery():
    return render_template("site/gallery.html", albums=svc.published_albums())


@bp.route("/gallery/<slug>")
def album(slug):
    a = GalleryAlbum.query.filter_by(slug=slug, published=True).first_or_404()
    if not a.photos:
        abort(404)
    return render_template("site/album.html", a=a)


@bp.route("/news")
def news():
    kind = request.args.get("type", "")
    kind = kind if kind in dict(NEWS_CATEGORIES) else ""
    page = max(1, request.args.get("page", 1, type=int))
    items = svc.posts(category=kind or None)
    pages = max(1, -(-len(items) // PER_PAGE))
    page = min(page, pages)
    return render_template("site/news.html", items=items[(page - 1) * PER_PAGE: page * PER_PAGE], kind=kind, page=page,
                           pages=pages, categories=NEWS_CATEGORIES)


@bp.route("/news/<slug>")
def post(slug):
    p = SitePost.query.filter_by(slug=slug, published=True).first_or_404()
    if p.published_on > svc.today():
        abort(404)
    related = [x for x in svc.posts(limit=4) if x.id != p.id][:3]
    return render_template("site/post.html", p=p, related=related)


@bp.route("/faq")
def faq():
    return render_template("site/faq.html", faqs=svc.published_rows(Faq))


@bp.route("/contact")
def contact():
    return render_template("site/contact.html", form={}, branches=svc.site_ctx()["branches"])


@bp.route("/reviews", methods=["GET", "POST"])
@limiter.limit("6 per hour", methods=["POST"])
def reviews():
    is_portal_user = (current_user.is_authenticated and current_user.role
                      and current_user.role.name in ("student", "parent"))
    existing = Testimonial.query.filter_by(user_id=current_user.id).first() if is_portal_user else None
    if request.method == "POST":
        if request.form.get("website"):
            flash("Thank you for your review!", "success")
            return redirect(url_for("site.reviews"))
        try:
            row, is_live = svc.submit_public_review(request.form, current_user)
            flash("Thank you! Your review is now live on the website." if is_live
                  else "Thank you! Your review has been submitted and will appear once approved.", "success")
            return redirect(url_for("site.reviews"))
        except ValueError as e:
            flash(str(e), "danger")
    if request.method == "POST":
        form = request.form
    elif existing:
        form = {"name": existing.name, "role_text": existing.role_text or "", "rating": str(existing.rating), "text": existing.text}
    elif is_portal_user:
        form = {"name": current_user.full_name, "role_text": svc.portal_default_role(current_user), "rating": "5", "text": ""}
    else:
        form = {"name": "", "role_text": "", "rating": "5", "text": ""}
    return render_template("site/reviews.html", reviews=svc.published_reviews(), summary=svc.rating_summary(),
                           form=form, is_portal_user=is_portal_user, existing=existing)


@bp.route("/p/<slug>")
def page(slug):
    p = SitePage.query.filter_by(slug=slug, published=True).first_or_404()
    return render_template("site/page.html", p=p)


# ------------------------------------------------------------------ search engines
@bp.route("/sitemap.xml")
def sitemap():
    rows = []
    for path, last in svc.sitemap_entries():
        rows.append(f"<url><loc>{svc.abs_url(path)}</loc>" + (f"<lastmod>{last.isoformat()}</lastmod>" if last else "") + "</url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "\n".join(rows) + "\n</urlset>\n")
    resp = Response(xml, mimetype="application/xml")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@bp.route("/robots.txt")
def robots():
    """Only the public website is for search engines. Everything behind the sign-in stays out."""
    allow = ["/$", "/about", "/courses", "/faculty", "/results", "/reviews", "/gallery", "/news", "/faq", "/contact", "/p/", "/enquire/",
             "/site-media/", "/static/", "/share-card.png", "/pwa/icon/"]
    lines = ["User-agent: *", "Disallow: /"] + [f"Allow: {a}" for a in allow] + ["", f"Sitemap: {svc.abs_url('/sitemap.xml')}", ""]
    resp = Response("\n".join(lines), mimetype="text/plain")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@bp.route("/site-media/<filename>")
def media_file(filename):
    """Pictures uploaded in the CMS. Random file names never change, so browsers may keep them for a year."""
    from app.utils.file_upload import resolve_upload_path
    safe = os.path.basename(filename)
    if safe != filename or not resolve_upload_path(svc.SITE_FOLDER, safe):
        abort(404)
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], svc.SITE_FOLDER)
    resp = send_from_directory(folder, safe)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp
