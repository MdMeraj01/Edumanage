# EduManage

Complete tuition management system — single institute, multiple branches, six roles.
Stack: Flask · MySQL · SQLAlchemy · Bootstrap 5 · vanilla JS.

## Phase 1 status (foundation)
Done: project setup, MySQL config, app factory, 11 core tables, authentication
(login, logout, lockout, forced password change, audit + login logs), 6 roles,
permission system (`module.action`), branch isolation helpers, role dashboards, tests.

## Phase 2 status (Owner dashboard + branch management)
Done: mobile-friendly app shell (slide-in menu on phones, tables turn into cards),
owner dashboard (stats, branch cards, recent activity), branch add / edit / activate / deactivate,
branch admin accounts (temporary password, reset, disable), institute profile with logo,
academic sessions (add, edit, make current). **No new database tables, so no migration is needed.**

## Phase 3 status (Admissions + Students)
Done: admission applications (walk-in or pending approval), approve / reject, automatic
admission number (e.g. `MAIN-2627-0001`) and institute-wide student ID (`STU000001`, never changes),
student list with search and filters, student profile, edit, active / inactive / left,
branch transfer with history, student login creation, photo and document uploads (private files),
parent / guardian details stored on the student (parent accounts come in Phase 4).
**New tables -> run the migration** (see below).

```bash
flask --app app db migrate -m "phase 3 admissions and students"
flask --app app db upgrade
```
Forgot / broke a password? `flask --app app reset-password USERNAME` (no SQL needed).

## Phase 4 status (Teachers, Staff, Parents)
Done: teacher and staff records (with branch, photo, documents, status), sign-in accounts for
teachers and accountants, parent accounts created from a student's guardian details (siblings share one parent
by phone number), link / unlink children, role dashboards for teacher, student, parent and branch admin.
**New tables** (teachers, staff, employee_documents, parents, student_parents): run `flask --app app init-db`.
Salary details are added in Phase 8.

## Phase 5 status (Courses, Batches, Timetable)
Done: courses and subjects (starter set for Class 8-10, 11-12, NEET, JEE, MHT-CET), rooms, batches
(one subject + one teacher + own fee), student enrollment (a student can be in many batches, each with its own fee),
seat limit, male / female count per batch, weekly timetable with clash checks (teacher, room, batch, and the student's
own other batches), teacher / student / parent dashboards with today's lectures, branch-transfer ends old seats.
**New tables** (courses, subjects, course_subjects, rooms, batches, batch_students, timetable_slots):
run `flask --app app init-db`, then `flask --app app sync-permissions` (teachers become view-only on timetable).

## Phase 6 status (Attendance, location, leave)
Done: lecture sessions made from the timetable, branch location + QR code, teacher start-class check-in (QR + GPS),
on-time / late tracking, student attendance by teacher (location checked), student self check-in (GPS), live board,
teacher punctuality and batch attendance reports, leave requests (teacher / student / parent) with approval,
attendance pages for student and parent.
**New tables** (branch_geo, lecture_sessions, attendance_records, leave_requests): run `flask --app app init-db`.
**Location needs HTTPS.** Phones only share GPS on `https://` pages (or localhost). Deploy to a host with HTTPS
(Render gives it free) before testing check-in on phones. Admin must set the branch location first
(Location & QR page, standing inside the tuition).

## Phase 7 status (Fees, payments, receipts)
Done: fee dues made automatically when a student joins a batch (monthly / per quarter / yearly / one-time, or
"pay the whole fee now" with an optional discount), collecting full or part payments (cash, UPI, card, bank, cheque),
receipt numbers per branch and session, printable receipt page and PDF, pending-fees list, payment history,
Excel exports, discount / cancel due / cancel payment / refund (owner and branch admin only), custom charges
(late fee, books, test series), settings for the monthly due day, student and parent fee pages with receipts.
**New tables** (fee_dues, payments, payment_allocations, refunds): run `flask --app app init-db`.
Then run `flask --app app sync-permissions` and `flask --app app generate-dues` (creates dues for students who were
already in batches).
Receipt PDFs use reportlab, so no extra system libraries are needed on Windows.

## Phase 8 status (Expenses, salary, payroll, financial report)
Done: expenses with categories and bill upload, salary setup per person (fixed, per lecture, or fixed + per lecture,
optional deduction per missed lecture), monthly payroll drafts built from attendance (lectures taught and missed),
adjustments (allowance, bonus, deduction with a note), finalize, part or full salary payments, salary slips (page + PDF),
teachers see their own slips, financial report (fees received, expenses, salaries, profit, last 6 months chart,
branch-wise comparison for the owner), Excel exports. Attendance page now shows each student's photo and name with
Present / Late / Absent buttons under it.
**New tables** (expense_categories, expenses, salary_structures, payrolls, salary_payments):
run `flask --app app init-db`.

## Phase 9 status (Exams, marks, results, marksheets)
Done: exams per branch and session (unit test, monthly, mid-term, final, mock), one paper per batch with date, time,
maximum and passing marks (add many batches at once), marks entry per paper (write `AB` for absent, blank = not entered;
one wrong cell saves nothing), teachers enter marks only for their own batches and submit (lock) the paper, only an admin
can unlock, results with total, percentage, grade (A+ to F), pass / fail (failing any paper fails the exam), rank (ties share a
rank) and a subject summary (average, highest, passed), publish / unpublish (every paper must be submitted first; students and
parents see nothing until published; a published exam is frozen), printable marksheet page and PDF, Excel export of the whole
exam, "Marks to enter" box on the teacher dashboard, "My results" for students and "Results" for each child on the parent page.
The grade scale is `GRADE_SCALE` at the top of `app/services/exam_service.py`.
**Permissions changed:** teachers can now only *view* exams and enter marks (no create / edit / delete of exams).
**New tables** (exams, exam_papers, exam_marks): run `flask --app app init-db`,
then `flask --app app sync-permissions` (applies the new teacher permissions).

## Phase 10 status (Homework and study materials)
Done: **Homework** is given to one batch with title, details, last date and an optional file (PDF, image, Word, PowerPoint,
Excel, text, up to 10 MB). The teacher gets a **checking sheet**: Done / Partly done / Not done per student with a short remark
(blank = not checked yet). Homework list shows due labels ("Due tomorrow") and how many students are checked.
**Study materials** are files or links shared with one batch (links must start with http:// or https://).
Teachers work only with the batches they teach, branch admins with their branch, the owner with everything.
Students see homework and materials of the batches they are actively enrolled in (a student who left a batch stops seeing
new content), with their own check status. Parents see homework of their children (not materials) with the teacher's note.
Uploaded files are private: every download checks role, branch and enrolment, and the real file content is verified
(a `.pdf` must be a PDF, `.docx` a real Office file, and so on). Office files and text always download instead of opening in the browser.
**New tables** (homework, homework_checks, study_materials): run `python -m flask --app app init-db`.

## Phase 11 status (ID cards, certificates, document center)
Done:
- **ID cards** for students, teachers and staff: issue a card, print one (front and back, credit-card size) or tick many and
  print A4 sheets (10 a page, backs mirrored for double-sided printing). Cards are valid until the end of the current session.
  Replacing a damaged or lost card closes the old one. The QR on the back opens a public page that says whether the card is
  genuine, expired or no longer valid, and shows only name, role, ID, branch and validity (no photo, phone or address).
- **Certificates** (bonafide, character, course completion, transfer / leaving, achievement) with numbers like
  `CRT-MAIN-2627-0001`, a printable A4 PDF with QR code, and a public verification page. Pending fees block a transfer
  certificate unless the admin allows it. Certificates are never deleted: a wrong one is cancelled (stamped CANCELLED, number
  stays used) and a new one is issued.
- **Document center**: a library of circulars, forms, syllabus and rules shared with everyone, teachers only, or students and
  parents (per branch, or all branches by the owner), plus one searchable list of every paper uploaded on student, teacher and
  staff profiles.
- Students and parents get a **Documents** page: ID card, issued certificates and the library files meant for them.
Notes: names are printed with the standard PDF fonts, so use English (Latin) letters for names on cards and certificates.
Set `PUBLIC_BASE_URL` in `.env` when the app runs behind a proxy so QR codes open the real website address.
JSON column: certificates need MySQL 5.7 or newer.
**Permissions changed:** teachers can now see the document library (documents.view).
**New tables** (id_cards, certificates, institute_documents): run `python -m flask --app app init-db`,
then `python -m flask --app app sync-permissions`.

## Phase 12 status (Enquiries, notices, notifications, communication)
Done:
- **Enquiries**: write down every call and walk-in. Each open enquiry always has a next follow-up date (blank = tomorrow), every
  contact is a note in its history (call / WhatsApp / visit), and a lead can be New, Contacted, Visit / demo planned, Admitted or
  Lost (a reason is required). The same phone number cannot be entered twice while its enquiry is open (it matches `+91 98765 43210`
  and `9876543210` as the same number). **Create admission** opens the admission form already filled from the enquiry, and saving it
  marks the enquiry as Admitted. Filters (due today, overdue, no date, source), stat cards, Excel export, and a follow-up card on the
  Branch Admin dashboard.
- **Public enquiry form** at `/enquire/` (no sign-in, 6 a day per IP, hidden spam trap). A repeat enquiry from the same phone adds a
  note instead of a second lead. Put this link on your website or poster.
- **Notices** with an audience (everyone, teachers, students and parents, optionally one batch), pin to top, "show until" date and
  an optional file. People see only the notices meant for them.
- **Notifications**: a bell in the top bar with an unread count and an inbox. Publishing a notice, giving homework, publishing exam
  results and issuing a certificate notify the students and their parents who have a login. A failure here can never undo the real action.
- **Messages** (Communication): send to a batch, all students (or one class), students with overdue fees (fee reminder) or all
  teachers. Each person gets their own text (`{student}`, `{class}`, `{amount_due}`, `{institute}`), a record of who received it, and a
  one-tap **WhatsApp link** per parent with the text already written (no WhatsApp/SMS gateway is connected). Email is optional.
Email (optional): set `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_USE_TLS`, `MAIL_DEFAULT_SENDER` in `.env`.
Without `MAIL_SERVER` the "Also send by email" box is disabled. Set `DEFAULT_COUNTRY_CODE` (default 91) for the WhatsApp links.
Only people with a login get bell notifications; everyone else is reached through the WhatsApp links or by email.
**New tables** (enquiries, enquiry_notes, notices, notifications, messages, message_recipients): run
`python -m flask --app app init-db`. No permission changes, so `sync-permissions` is not needed this time.

## Install as an app + real-time notifications (extra, on top of Phase 12)
**Installable app (PWA).** Open the website on a phone and it can be installed like a normal app, with the institute's logo as the icon
(or its initials if no logo is uploaded). Android Chrome shows an Install button; on iPhone / iPad use Safari -> Share -> Add to Home Screen.
**Permission question.** The first time someone opens the app, a friendly box asks "Allow notifications?" (a tap is needed; that is how phones
work). On iPhone it first explains how to add the app to the Home Screen, because iPhone only allows notifications for installed apps (iOS 16.4+).
**Real-time push.** The moment something is saved, the right people's phones buzz, even when the app is closed. If a phone cannot receive push,
the bell still updates by itself within a minute. **App-icon badge:** the number of unread notifications is shown on the app icon
(iPhone shows the number; on Android the launcher shows a dot or number).
**Settings:** menu -> Notification settings: turn on / off, send a test, install, and remove old devices. Signing out detaches the phone, so the next
person on the same phone never sees someone else's notifications.

**Who is told what** (nobody else gets it):
| Event | Notified |
|---|---|
| Payment received / cancelled, refund, discount, new charge, fee removed | that student + their parents |
| Joined or left a batch | that student + parents (and the batch teacher on joining) |
| Teacher of a batch changed | old teacher, new teacher, the batch's students + parents |
| Timetable slot added / removed | the batch's students + parents, that teacher |
| Class cancelled / back on | the batch's students + parents, the teacher |
| Marked absent or late | that student + parents (not the rest of the class) |
| Student checks in at class | that student's parents |
| Leave requested | the branch admins |
| Leave approved / rejected | the person who asked (and the student's parents) |
| Salary slip ready, salary paid / cancelled | that teacher or staff member |
| Exam scheduled | that batch's students + parents, the teacher (new **Exams** page for students and parents) |
| Results published | students who have a result + their parents |
| Homework given | the batch's students + parents |
| Homework marked not done / partly done | that student + parents |
| Study material shared | the batch's students |
| Certificate issued, ID card ready | that student / teacher / staff member (+ parents) |
| Notice, document, message | its audience |
| New enquiry | the branch admins |
| Password reset by the office | that user |
**Automatic reminders** (each is sent only once): fee due tomorrow / today / 3, 7 and 14 days late, homework due tomorrow (not done yet), exam
tomorrow, enquiry follow-ups waiting, birthdays, and "class starts in 30 minutes". Press **Messages -> Send reminders now**, or schedule these commands
(Windows Task Scheduler or cron; use the venv's python):
`python -m flask --app app send-reminders` once a day in the evening, and `python -m flask --app app send-class-reminders` every 10 minutes.

**Needs HTTPS.** Phones only install apps and allow push on a secure website (https://). `http://localhost` works on your computer for testing. To test on
a phone before you have a real domain, use a tunnel such as `cloudflared tunnel --url http://localhost:5000` or ngrok, and open the https address it prints.
**Setup:** `python -m pip install -r requirements.txt` (adds `pywebpush`), then `python -m flask --app app init-db` (new tables: push_subscriptions,
reminders_sent). The push keys are created automatically the first time and kept in `generated/vapid_keys.json`; back this file up (if it is lost, everyone
has to turn notifications on again). Optional in `.env`: `VAPID_SUBJECT=mailto:office@yourinstitute.com` (use a real address or your https site address),
or your own `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` (`python -m flask --app app generate-vapid` prints a pair).

## Phase 15 status (public tuition website + CMS)
The address `/` is now your public website (the installed phone app still opens straight into the panel). No sign-in is needed to see it.
**Public pages:** Home, About, Courses (each with its own page and an "Enquire about this course" button), Faculty, Results and toppers, Gallery
(albums with a picture viewer), News and events, FAQs, Contact (branches, directions, Google Map, enquiry form), your own pages (`/p/<address>`),
and the admission enquiry form at `/enquire/`. It is fast, works on phones, and has a WhatsApp button, a sticky menu, an announcement bar and
a login button (or "Dashboard" when you are already signed in).
**CMS (menu: Website, owner only):** Settings (headline, picture, numbers, contact, social links, colour, SEO, footer) and editors for Pages,
News and events, Courses, Faculty, Results and toppers, Testimonials, FAQs and Gallery. Everything can be hidden or shown with one click, ordered with
a number, and a news post with a future date appears on that day. The text editor has bold, headings, lists, links and quotes.
**Safe by design:** text from the editor is cleaned on save and again when shown (no scripts, frames, styles or unsafe links can get through);
pictures are checked, re-encoded, shrunk to 1600 px and stripped of camera data; Google Map accepts only the Google embed code; links must be
https://; the enquiry form has a spam trap and a rate limit.
**Search engines:** page titles and descriptions, canonical addresses, Open Graph (nice WhatsApp / Facebook previews), schema.org data for the
institute and for courses, `sitemap.xml`, `robots.txt` (only the public pages are allowed; the panel is kept out) and optional Google Analytics.
**Sample content:** Website -> Add sample content fills the site with example courses, FAQs, testimonials, results, news and pages so you can see it
complete; "Remove sample content" deletes only those items, never what you wrote.
**New tables** (site_pages, site_posts, web_courses, web_faculty, web_achievers, web_testimonials, web_faqs, web_albums, web_photos): run
`python -m flask --app app init-db`. No new packages and no permission changes.
Set `PUBLIC_BASE_URL=https://yourdomain.com` in `.env` so the sitemap and share links use your real address. Use real photos and results only with
the student's or parent's permission.

## Setup
```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # then edit DB_* values and SECRET_KEY
```
WeasyPrint needs system libraries on Linux/macOS (Pango). It is only used from Phase 7+,
so if install fails now, remove it from requirements.txt temporarily.

## Database
```sql
CREATE DATABASE edumanage CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```
```bash
flask --app app db init           # first time only
flask --app app db migrate -m "phase 1 foundation"
flask --app app db upgrade
flask --app app seed              # roles, permissions, institute, main branch, owner
flask --app app run
```
Open http://127.0.0.1:5000 and sign in with OWNER_USERNAME / OWNER_PASSWORD from `.env`.
You will be asked to change the password on first login.

## Tests
```bash
pytest
```
(Tests use in-memory SQLite, no MySQL needed. If an old `conftest.py` exists in the project root, delete it - tests/conftest.py replaces it.)

## Rules to follow in every later phase
1. Every branch-specific table gets `branch_id`; query through `scope_to_branch()`.
2. Protect routes with `@role_required(...)` or `@permission_required("module.action")`.
3. Call `log_action()` for create / update / delete of important records.
4. Never delete financial records — reverse them with a new entry.

## AI assistant (Google Gemini)
**Setup (2 minutes).** 1) `python -m pip install -r requirements.txt` (adds `requests`). 2) Put your key in `.env`: `GEMINI_API_KEY=...`
(get one at https://aistudio.google.com/apikey). 3) Restart the app and run `python -m flask --app app ai-check` to test the key.
No key = every AI button stays hidden and the app works exactly as before. `AI_ENABLED=0` switches AI off. No database change, no migration.
`GEMINI_MODEL` defaults to `gemini-flash-latest` (always Google's current Flash model); write a fixed name there to pin one.

**Where AI is used** (AI only writes a DRAFT: a person reads it and presses the real button; nothing is sent or saved by the AI):
| Place | Who | What it does |
|---|---|---|
| Messages -> New message | Owner, Branch admin | Writes / improves a message in English, Hindi, Marathi or Hinglish; keeps `{student}`, `{class}`, `{amount_due}`, `{institute}` working |
| Notices -> New notice | Owner, Branch admin | Writes the title and text of a notice |
| Enquiry page | Owner, Branch admin | Lead summary, hot / warm / cold, next step, ready WhatsApp message |
| Marksheet (admin view) | Owner, Branch admin | Teacher remark, parent summary, subjects to practise |
| Give homework | Teacher (own batches), admins | Title and practice questions for a topic |
| Financial report | Owner, Branch admin, Accountant | Plain-language reading of the totals |
| Website -> Pages / News / Courses / FAQs | Owner | Drafts website text (cleaned by the CMS sanitizer) |
| "Ask AI" button (bottom right) | Owner, Branch admin | Answers questions about students, fees, enquiries, this month's money, from a snapshot limited to the person's own branch |
| Public website chat (bottom left) | Visitors | Answers only from the website's own content (courses, FAQs, contact); sends them to the enquiry form |

**Privacy.** Phone numbers, e-mails, addresses, photos and documents are never sent to Gemini. Students are sent by first name only; the
"Ask AI" snapshot uses student IDs, not names (`AI_SEND_STUDENT_NAMES=1` changes that). Text typed by visitors or staff is fenced as data so
it cannot give the AI new instructions. Each use is written to the audit log (who and which feature, never the text).
Note: on Google's free tier, prompts may be used to improve Google's products; use a paid / billing-enabled key if that matters to you.
**Limits.** `AI_USER_LIMIT` (default 60 per hour per person) and `AI_PUBLIC_CHAT_LIMIT` (default 20 per hour, 100 per day per visitor).
Limits are counted in memory per server process; for several workers set `RATELIMIT_STORAGE_URI` to Redis.
**Tests:** `python -m pytest tests/test_ai.py` (Gemini is faked; no key or internet needed).
