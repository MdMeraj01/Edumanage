# Phase 1 schema

| Table | Purpose |
|---|---|
| institutes | Single institute record |
| institute_settings | Key/value settings |
| branches | Branches (code unique, one is_main) |
| branch_settings | Per-branch key/value settings |
| roles | 6 fixed roles; owner has is_super |
| permissions | `module.action` codes (view/create/edit/delete) |
| role_permissions | Role <-> permission link |
| users | Login accounts; role_id, branch_id (NULL for owner) |
| academic_sessions | e.g. 2026-27, one is_current |
| audit_logs | Who did what, where, when |
| login_logs | Every login attempt (success/fail, IP) |

Later phases add students, parents, etc. with `branch_id` on branch-specific rows.


# Phase 9 tables (exams)

| Table | Purpose |
|---|---|
| exams | One exam of one branch + session (name unique per branch and session). `results_published` controls what students / parents can see |
| exam_papers | One paper per exam and batch (unique): date, optional time and duration, `max_marks`, `pass_marks`, `locked` (submitted by the teacher; only an admin unlocks) |
| exam_marks | A student's entry in a paper (unique per paper + student): `marks`, or `absent` = true. No row means not entered yet |

Results (totals, percentage, grade, rank) are calculated when needed from `exam_marks`, so they can never disagree with the marks.


# Phase 10 tables (homework and study materials)

| Table | Purpose |
|---|---|
| homework | Work given to one batch: title, details, `assigned_on`, `due_date`, optional private attachment |
| homework_checks | Teacher's note for one student on one homework (unique per homework + student): done / partial / not_done, remark. No row = not checked yet |
| study_materials | A file or a link shared with one batch. Files are stored privately under uploads/materials |


# Phase 11 tables (ID cards, certificates, document library)

| Table | Purpose |
|---|---|
| id_cards | Every ID card ever issued to a student / teacher / staff member (`person_kind` + `person_id`). One `active` card per person; replaced, lost or cancelled cards stay for history. `token` is the secret in the QR link |
| certificates | Certificates issued to students: unique `certificate_no`, type, `fields` (JSON with the type-specific details), status `issued` / `cancelled`. Never deleted |
| institute_documents | Library files with category and audience (all / teachers / students). `branch_id` empty = every branch |


# Phase 12 tables (enquiries, notices, notifications, messages)

| Table | Purpose |
|---|---|
| enquiries | A lead before any application: contact, class of interest, source, status (new / contacted / visit / converted / lost), `next_follow_up`, link to the admission it became. `phone_key` (last 10 digits) finds repeats |
| enquiry_notes | History of one enquiry: how they were contacted, what was said, who and when |
| notices | Announcements with audience (all / teachers / students_parents), optional batch, pin, expiry and file. `branch_id` empty = every branch |
| notifications | One row per person per event for the bell: title, short text, a link inside the site, read state |
| messages | A message sent to a group (log): subject, text, audience, counts for app / email |
| message_recipients | Each person who got it, with their own personalised text, phone, and in-app / email status. The WhatsApp links are built from this |


# App and real-time notifications

| Table | Purpose |
|---|---|
| push_subscriptions | One row per phone / browser that allowed notifications: the push address (`endpoint`, unique by `endpoint_hash`), its keys, a device label, failure counter. A device belongs to whoever is signed in on it; dead devices are removed automatically |
| reminders_sent | Keys of automatic reminders already sent (for example `fee:12:2026-11-20:1`), so a reminder is never sent twice |


# Public website and CMS

| Table | Purpose |
|---|---|
| site_pages | Your own pages at /p/<slug>: body (cleaned HTML), description, menu flag and order, published |
| site_posts | News, events and achievements: category, summary, body, cover picture, `published_on` (a future date hides it until then), pinned |
| web_courses | Courses as visitors see them: tagline, audience, duration, fee text, highlights and topics (one per line), featured on home |
| web_faculty / web_achievers / web_testimonials / web_faqs | People, toppers, parent and student feedback (1-5 stars), questions and answers. All have `sort_order` and `published` |
| web_albums / web_photos | Gallery albums and their pictures (an album shows once it has a photo). Files live in uploads/site with random names |
Website settings (headline, contact, social links, colour, SEO) are rows in `institute_settings` with keys `site.<name>`.
Every content table has `is_sample` so "Remove sample content" never touches your own content.
