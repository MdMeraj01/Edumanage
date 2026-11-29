"""The website editor. Owner only (module `website`)."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from markupsafe import Markup
from extensions import db
from app.models import GalleryAlbum, GalleryPhoto, Institute
from app.services import site_service as svc
from app.utils.decorators import role_required, permission_required
from app.utils.html_sanitize import clean_html

bp = Blueprint("cms", __name__, url_prefix="/cms")


def guard(code):
    def deco(view):
        return role_required("owner")(permission_required(code)(view))
    return deco


@bp.app_template_filter("cleanhtml")
def cleanhtml_filter(value):
    """Rich text shown inside the editor is cleaned again, so a half-typed draft can never run a script."""
    return Markup(clean_html(value or ""))


def _ent(key):
    if key not in svc.ENTITIES:
        abort(404)
    return svc.ENTITIES[key]


def _values(ent, obj):
    return {f["name"]: getattr(obj, f["name"], None) for f in ent["fields"]}


# ------------------------------------------------------------------ overview
@bp.route("/")
@guard("website.view")
def index():
    cards = []
    for key, ent in svc.ENTITIES.items():
        total = ent["model"].query.count()
        live = ent["model"].query.filter_by(published=True).count()
        cards.append({"key": key, "ent": ent, "total": total, "live": live, "pending": total - live})
    s = svc.get_settings()
    inst = Institute.query.first()
    tips = []
    if not (inst and inst.logo):
        tips.append(("Add your logo", url_for("settings.institute")))
    if not s.get("hero_image"):
        tips.append(("Add a main picture for the home page", url_for("cms.settings") + "#home"))
    if not s.get("phone") or not s.get("address"):
        tips.append(("Add your phone and address", url_for("cms.settings") + "#contact"))
    if not s.get("whatsapp"):
        tips.append(("Add a WhatsApp number so parents can message you", url_for("cms.settings") + "#contact"))
    if not s.get("map_embed"):
        tips.append(("Add a Google Map", url_for("cms.settings") + "#contact"))
    if not s.get("meta_description"):
        tips.append(("Write a description for Google", url_for("cms.settings") + "#seo"))
    has_sample = any(m.query.filter_by(is_sample=True).count() for m in svc.SAMPLE_MODELS)
    return render_template("cms/index.html", cards=cards, tips=tips, has_sample=has_sample)


# ------------------------------------------------------------------ settings
@bp.route("/settings", methods=["GET", "POST"])
@guard("website.edit")
def settings():
    if request.method == "POST":
        try:
            svc.save_settings(request.form, request.files, current_user)
            flash("Website settings saved.", "success")
            return redirect(url_for("cms.settings"))
        except ValueError as e:
            flash(str(e), "danger")
    values = svc.get_settings()
    if request.method == "POST":
        values.update({k: v for k, v in request.form.items()})
    return render_template("cms/settings.html", groups=svc.SETTING_GROUPS, values=values)


# ------------------------------------------------------------------ the editable things
@bp.route("/<key>/")
@guard("website.view")
def list_(key):
    ent = _ent(key)
    items = svc.list_entities(key)
    status = request.args.get("status", "all")
    counts = {"all": len(items), "live": sum(1 for x in items if x.published),
              "pending": sum(1 for x in items if not x.published)}
    if status == "live":
        items = [x for x in items if x.published]
    elif status == "pending":
        items = [x for x in items if not x.published]
    else:
        status = "all"
    return render_template("cms/list.html", key=key, ent=ent, items=items, status=status, counts=counts)


@bp.route("/<key>/new", methods=["GET", "POST"])
@guard("website.create")
def new(key):
    ent = _ent(key)
    if request.method == "POST":
        try:
            obj = svc.save_entity(key, request.form, request.files, current_user)
            flash(f"{ent['label']} saved." + (" Now add photos to it." if key == "albums" else ""), "success")
            return redirect(url_for("cms.edit", key=key, oid=obj.id) if key == "albums" else url_for("cms.list_", key=key))
        except ValueError as e:
            flash(str(e), "danger")
    return render_template("cms/form.html", key=key, ent=ent, obj=None, posted=request.method == "POST",
                           values=request.form if request.method == "POST" else svc.entity_defaults(ent))


@bp.route("/<key>/<int:oid>/edit", methods=["GET", "POST"])
@guard("website.edit")
def edit(key, oid):
    ent = _ent(key)
    obj = db.get_or_404(ent["model"], oid)
    if request.method == "POST":
        try:
            svc.save_entity(key, request.form, request.files, current_user, obj)
            flash(f"{ent['label']} saved.", "success")
            return redirect(url_for("cms.edit", key=key, oid=oid) if key == "albums" else url_for("cms.list_", key=key))
        except ValueError as e:
            flash(str(e), "danger")
            db.session.refresh(obj)
    return render_template("cms/form.html", key=key, ent=ent, obj=obj, posted=request.method == "POST",
                           values=request.form if request.method == "POST" else _values(ent, obj))


@bp.route("/<key>/<int:oid>/delete", methods=["POST"])
@guard("website.delete")
def delete(key, oid):
    ent = _ent(key)
    obj = db.get_or_404(ent["model"], oid)
    svc.delete_entity(key, obj, current_user)
    flash(f"{ent['label']} deleted.", "success")
    return redirect(url_for("cms.list_", key=key))


@bp.route("/<key>/<int:oid>/toggle", methods=["POST"])
@guard("website.edit")
def toggle(key, oid):
    ent = _ent(key)
    obj = db.get_or_404(ent["model"], oid)
    live = svc.toggle_published(obj, current_user)
    flash(f"{ent['label']} is now {'live on the website' if live else 'hidden'}.", "success")
    return redirect(url_for("cms.list_", key=key))


# ------------------------------------------------------------------ gallery photos
@bp.route("/albums/<int:oid>/photos", methods=["POST"])
@guard("website.edit")
def photos(oid):
    album = db.get_or_404(GalleryAlbum, oid)
    try:
        n = svc.add_photos(album, request.files.getlist("photos"), current_user)
        flash(f"{n} photo{'s' if n != 1 else ''} added.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("cms.edit", key="albums", oid=oid))


@bp.route("/photos/<int:pid>/delete", methods=["POST"])
@guard("website.edit")
def photo_delete(pid):
    photo = db.get_or_404(GalleryPhoto, pid)
    album_id = photo.album_id
    svc.delete_photo(photo, current_user)
    flash("Photo deleted.", "success")
    return redirect(url_for("cms.edit", key="albums", oid=album_id))


@bp.route("/photos/<int:pid>/cover", methods=["POST"])
@guard("website.edit")
def photo_cover(pid):
    photo = db.get_or_404(GalleryPhoto, pid)
    svc.set_cover(photo, current_user)
    flash("Cover picture changed.", "success")
    return redirect(url_for("cms.edit", key="albums", oid=photo.album_id))


@bp.route("/photos/<int:pid>/caption", methods=["POST"])
@guard("website.edit")
def photo_caption(pid):
    photo = db.get_or_404(GalleryPhoto, pid)
    photo.caption = (request.form.get("caption") or "").strip()[:150] or None
    db.session.commit()
    flash("Caption saved.", "success")
    return redirect(url_for("cms.edit", key="albums", oid=photo.album_id))


# ------------------------------------------------------------------ sample content
@bp.route("/sample/load", methods=["POST"])
@guard("website.create")
def sample_load():
    n = svc.load_sample(current_user)
    flash(f"Sample content added ({n} items). Edit or delete it, or press “Remove sample content” when you are ready." if n
          else "Sample content is already there.", "success")
    return redirect(url_for("cms.index"))


@bp.route("/sample/remove", methods=["POST"])
@guard("website.delete")
def sample_remove():
    n = svc.remove_sample(current_user)
    flash(f"{n} sample item{'s' if n != 1 else ''} removed.", "success")
    return redirect(url_for("cms.index"))
