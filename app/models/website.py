from datetime import date
from extensions import db
from .mixins import TimestampMixin

NEWS_CATEGORIES = [("news", "News"), ("event", "Event"), ("achievement", "Achievement"), ("notice", "Admission notice")]


class SampleMixin:
    """Content made by 'Load sample content', so it can be removed again without touching the real content."""
    is_sample = db.Column(db.Boolean, default=False, nullable=False)


class SitePage(TimestampMixin, SampleMixin, db.Model):
    """A custom page at /p/<slug> (Privacy policy, Fee structure, Admission process ...)."""
    __tablename__ = "site_pages"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    title = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text)                                   # sanitised HTML
    meta_description = db.Column(db.String(200))
    show_in_menu = db.Column(db.Boolean, default=False, nullable=False)
    menu_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)


class SitePost(TimestampMixin, SampleMixin, db.Model):
    """News, events and achievements."""
    __tablename__ = "site_posts"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    title = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(12), default="news", nullable=False)
    summary = db.Column(db.String(300))
    body = db.Column(db.Text)
    cover = db.Column(db.String(80))
    event_date = db.Column(db.Date)
    published_on = db.Column(db.Date, default=date.today, nullable=False, index=True)
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False, index=True)

    @property
    def category_label(self):
        return dict(NEWS_CATEGORIES).get(self.category, self.category)


class WebCourse(TimestampMixin, SampleMixin, db.Model):
    """A course as shown to visitors (separate from the Course used for batches, so the wording can be marketing-friendly)."""
    __tablename__ = "web_courses"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    title = db.Column(db.String(120), nullable=False)
    tagline = db.Column(db.String(200))
    badge = db.Column(db.String(40))
    audience = db.Column(db.String(80))                         # e.g. "Class 9 and 10"
    duration = db.Column(db.String(60))
    fee_text = db.Column(db.String(60))                         # free text, e.g. "From ₹1,500 a month"
    image = db.Column(db.String(80))
    description = db.Column(db.Text)
    highlights = db.Column(db.Text)                             # one per line
    syllabus = db.Column(db.Text)                               # one per line
    featured = db.Column(db.Boolean, default=False, nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)

    @property
    def highlight_list(self):
        return [x for x in (self.highlights or "").splitlines() if x.strip()]

    @property
    def syllabus_list(self):
        return [x for x in (self.syllabus or "").splitlines() if x.strip()]


class WebFaculty(TimestampMixin, SampleMixin, db.Model):
    __tablename__ = "web_faculty"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    role_title = db.Column(db.String(120))
    qualification = db.Column(db.String(150))
    experience = db.Column(db.String(60))
    bio = db.Column(db.Text)
    photo = db.Column(db.String(80))
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)


class Achiever(TimestampMixin, SampleMixin, db.Model):
    """A topper or a proud result."""
    __tablename__ = "web_achievers"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    headline = db.Column(db.String(150))                        # e.g. "AIR 245 in NEET"
    detail = db.Column(db.String(200))
    year = db.Column(db.String(10))
    course_name = db.Column(db.String(80))
    photo = db.Column(db.String(80))
    featured = db.Column(db.Boolean, default=False, nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)


class Testimonial(TimestampMixin, SampleMixin, db.Model):
    __tablename__ = "web_testimonials"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    role_text = db.Column(db.String(100))
    text = db.Column(db.Text, nullable=False)
    rating = db.Column(db.Integer, default=5, nullable=False)
    photo = db.Column(db.String(80))
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    source = db.Column(db.String(20), default="cms", nullable=False)

    @property
    def source_label(self):
        return {"cms": "Admin", "student": "Student portal", "parent": "Parent portal", "website": "Website"}.get(
            self.source or "cms", "Admin")


class Faq(TimestampMixin, SampleMixin, db.Model):
    __tablename__ = "web_faqs"
    id = db.Column(db.Integer, primary_key=True)
    question = db.Column(db.String(250), nullable=False)
    answer = db.Column(db.Text, nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)


class GalleryAlbum(TimestampMixin, SampleMixin, db.Model):
    __tablename__ = "web_albums"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(300))
    event_date = db.Column(db.Date)
    cover = db.Column(db.String(80))                            # empty = first photo
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    published = db.Column(db.Boolean, default=True, nullable=False)

    photos = db.relationship("GalleryPhoto", back_populates="album", cascade="all, delete-orphan",
                             order_by="GalleryPhoto.sort_order, GalleryPhoto.id")

    @property
    def photo_count(self):
        return len(self.photos)

    @property
    def cover_file(self):
        return self.cover or (self.photos[0].filename if self.photos else None)


class GalleryPhoto(TimestampMixin, db.Model):
    __tablename__ = "web_photos"
    id = db.Column(db.Integer, primary_key=True)
    album_id = db.Column(db.Integer, db.ForeignKey("web_albums.id"), nullable=False, index=True)
    filename = db.Column(db.String(80), nullable=False)
    caption = db.Column(db.String(150))
    sort_order = db.Column(db.Integer, default=0, nullable=False)

    album = db.relationship("GalleryAlbum", back_populates="photos")
