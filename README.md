> **DOrCare** is the name people see in the app. Its full name, **DOrSU Health and Wellness**, stays on certificates,
> prescriptions and other official documents.

# DOrSU Health and Wellness

Web system based on the paper *AI-Powered Medical Prescription Photo Recognition and
Digital Health Portal for Davao Oriental State University*.

## Run it on your computer

1. Install Python 3.10 or newer.
2. Install the Tesseract OCR program (it is separate from the Python packages).
   - Windows: use the UB Mannheim installer and add its folder to PATH.
   - Ubuntu: `sudo apt install tesseract-ocr`
   - macOS: `brew install tesseract`
3. In this folder:

        python -m venv .venv
        .venv\Scripts\activate          (macOS/Linux: source .venv/bin/activate)
        pip install -r requirements.txt
        flask --app app create-admin
        python app.py

4. Open http://127.0.0.1:5000

The administrator password must be at least 12 characters. A few unrelated words work well.

## Cloud database (Supabase)

Without this step the portal keeps its records in `instance/portal.db` on your computer. To keep them in a
Supabase PostgreSQL database instead:

1. In the [Supabase dashboard](https://supabase.com/dashboard) open the project **dorsu-health-portal**
   (Singapore), or create a project of your own.
2. Reset the database password in the project's database settings and keep it private.
3. Press **Connect** and copy the **Session pooler** connection string (port 5432). Leave
   `[YOUR-PASSWORD]` in it as it is. The Transaction pooler (port 6543) is refused.
4. In the project folder, with the website stopped:

        python -m pip install -r requirements.txt
        python database.py
        flask --app app create-admin
        python app.py

`python database.py` asks for the string and the password, creates any missing tables, writes and reads a
made-up row (then undoes it), and saves the setting in `instance/db.env`. That file holds the password: never
share or upload it.

| Command | Use |
|---|---|
| `python database.py --check` | Test the saved connection |
| `python database.py --off` | Go back to the file on this computer |

- **The cloud database starts empty.** Records in `instance/portal.db` are not copied, and stay there for
  `--off`.
- **Stays on your computer:** uploaded photos and PDFs, `secret.key`, the API key. Another computer using
  the same database would not have them, so run the portal from one computer.
- **Goes to Supabase:** accounts, password hashes, profile photos, signatures, readings, certificates,
  attendance, chat messages, notifications and the activity log.
- The tables are in a private `portal` schema with row level security on and no policies, so Supabase's
  public API keys cannot read them. The advisor's "RLS enabled, no policy" notes are expected. The portal
  does not use those keys.
- The setup file is `supabase/schema.sql`. It is safe to run again. It adds missing tables, not new columns
  to tables that already exist.
- The portal then needs internet access, and pages can load more slowly than with the local file.
- Free plan: a project with little activity for 7 days can be
  [paused](https://supabase.com/docs/guides/platform/free-project-pausing) (restore it from the dashboard),
  and there are no [backups to download](https://supabase.com/docs/guides/deployment/going-into-prod). Turn on two-factor
  sign-in for your Supabase account.
- **Use made-up data only.** You are responsible for what is stored and who can see it
  ([shared responsibility](https://supabase.com/docs/guides/deployment/shared-responsibility-model)), and
  Supabase asks for an agreement and a paid add-on for protected health information. Real student records
  need your Data Protection Officer's approval first (RA 10173).

## Courses

Students choose their course when they register, and can change it under **Account**. It shows on the ID
card, the person page, Users, the submission lists, attendance, the CSV exports and new Medical Certificates.
Search boxes on Users and the submission lists also match the course.

The list is `data/courses.txt`: one course per line under a `[heading]`. Edit it and restart the portal. It
was taken from the [CHED Region XI list](https://ro11.ched.gov.ph/programs-per-hei/) for DOrSU, except
Political Science and Psychology, which come from
[Wikipedia](https://en.wikipedia.org/wiki/Davao_Oriental_State_University). **Check the list with the
Registrar.** Majors and which campus offers a course are not recorded.

Accounts made before this update have no course. Those students see **Add your course** on their home page.
An admin can also set it under **Users**.

## AI model: Groq first, Cohere as backup

The AI reader and Health Chat use **Groq** (`qwen/qwen3.8-27b`) as the main model. If Groq fails or hits its limit,
the same request is sent automatically to **Cohere** Command A Vision (`command-a-vision-07-2025`). Set it up on the
server, either with the commands (the key stays hidden) or with these lines in `.env`, `instance/ai.env` or your host's
environment settings:

```
flask --app app set-ai-key         (paste the Groq key)
flask --app app set-backup-key     (paste the Cohere key)
```

```
GROQ_API_KEY=...
COHERE_API_KEY=...
```

Optional: `AI_MODEL`, `COHERE_MODEL` (model names), `AI_API_URL` (another OpenAI-style service as the main one),
`COHERE_API_URL`, and `AI_TIMEOUT` (seconds before the backup takes over; 40 with a backup, otherwise 90).
Check with `python ai_check.py` (`python ai_check.py models` lists the model names each service offers).
`python diagnose.py` shows which key files are read. **Never paste a key into a chat or send it to anyone.** If one was
shared, delete it in the provider's dashboard and create a new one.

**Privacy:** photos leave the server for Groq (or Cohere). Use sample or anonymised prescriptions unless the
university's Data Protection Officer has approved the provider's terms for real patient records.

## The backup AI (Groq)

Nothing to install: the server calls an online vision model over HTTPS.

1. Create a free key at https://console.groq.com/keys (account holder must be 18 or older).
2. In the project folder run `flask --app app set-ai-key` and paste the key (it is hidden while you paste).
   On a hosting service, set the environment variable `AI_API_KEY` instead.
3. Test it: `python ai_check.py`, or sign in as staff and open **AI reader**, **Run test**.
4. Uploads are then read automatically. There is no per-upload choice: with a key set, every prescription
   photo is sent to the AI service as soon as it is submitted. Laboratory Results are never sent to it.

The key can be in a `.env` file in the project folder or in `instance/ai.env` (which wins); the website and
`ai_check.py` read both. A line looks like `AI_API_KEY=your-key`. Never share or upload this file.

Each medicine is shown with a **How to take it** sentence, strength, form, amount, route, how often, when,
how long and total quantity. The sentence is built from those fields, so corrections change it. Anything not
on the prescription shows as *not written or not read*. The AI is told not to add uses or advice.

## The three submission paths

| Category | Where | What happens |
|---|---|---|
| Prescription | **Prescription** (AI Prescription Reader) | Read by the AI at once. Private until shared. |
| Laboratory Result | **Laboratory Result** | Sent to the clinic for manual review. No AI reading. |
| Medical Certificate | **Medical Certificate** | Request sent to the clinic. The doctor completes it; the e-signature is optional. |

**Share with Clinic for Verification.** The patient sees the AI reading immediately, labelled *not yet checked
by a nurse or doctor*, with warning lines on doubtful medicines. A medicine the AI could not read clearly is never shown as a guess:
the patient sees "could not be read" for it and is asked to share the photo. When 3 or more are unclear, nothing from the
reading is shown, only an alert and the **Share with Clinic** button (the clinic still sees the AI's attempt to correct it). Nurses, doctors and the
admin cannot see the photo or reading until the patient presses this button. It cannot be unshared. Once a
clinician edits the reading, it is hidden from the patient until they press **Completed**.

If the AI reading fails, the patient sees **No reading yet** and can press **Try again** or share the photo.
The older printed-text reader only pre-fills the clinic's editor.

**Privacy and terms. Read before deploying publicly.**

- Uploaded photos are sent to Groq (data stored in the United States, per https://console.groq.com/docs/your-data).
  Prescriptions usually show names and other details. The only notice is one sentence
  in the consent box on the registration page, so accounts created earlier have not seen it. Sharing with the
  clinic does not control this: the photo goes to the AI service even if it is never shared. For demonstrations,
  use sample or anonymised documents.
- Groq's agreement does not allow protected health information without a Business Associate Agreement, says
  its AI should not be used for medical advice or high-risk activities, and says inputs are not used for
  training (https://console.groq.com/docs/legal/services-agreement). Treat this as a demonstration feature.
  Real patient records need your Data Protection Officer's approval and a suitable agreement.
- Turn on **Zero Data Retention** in the Groq console under Data Controls.

**Limits and changes**

- The published limits for the default model `qwen/qwen3.8-27b` are 30 requests a minute, 1,000 a day,
  8,000 tokens a minute and 200,000 a day (https://console.groq.com/docs/rate-limits). Each photo uses a few
  thousand tokens, so expect only a few reads a minute and some dozens a day (an estimate). Check your account.
- The model is a **preview**, and Groq retired several vision models in 2026
  (https://console.groq.com/docs/deprecations). If the AI reader page says the model is gone, set `AI_MODEL`.
- Another service with an OpenAI-style API can be used, for example OpenRouter:
  `flask --app app set-ai-key --url https://openrouter.ai/api/v1 --model google/gemma-4-26b-a4b-it:free`.
  Free accounts there have 50 requests a day, and its terms need the same privacy check. Not tested here.

| Message | What to do |
|---|---|
| No API key | Run `flask --app app set-ai-key` |
| Rejected the API key | Create a new key and set it again |
| Does not offer this model | Set `AI_MODEL` to a current vision model |
| Free limit reached | Wait, then the patient presses **Try again** |
| Cannot reach the service | Check the server's internet access and firewall |
| Printed-text reader also failed | Install Tesseract |

The AI reads photos (JPG, PNG), not PDF files. `python diagnose.py` lists the last errors; no page shows them.

## Health Chat and Request a Doctor

Patients open **Health Chat** and describe how they feel. The AI assistant (same key and model as the
prescription reader) answers in Bisaya, Filipino or English with questions and simple self-care. It is told not
to diagnose and not to name or dose medicines. These are instructions to a model, not a guarantee.

**Accuracy.** No language model is always right. Three things reduce the risk:
- For headache, fever, cough, sore throat, diarrhoea or vomiting, stomach ache, dizziness and period pain, a fixed
  **Health guide** card is shown (`guide.py`, summarised from NHS pages and the WHO dengue fact sheet, with the
  source linked). The AI is told to take its advice only from the same text. The card appears even if the AI is off.
- A reply that names a listed medicine or a tablet or milligram dose is replaced with a fixed message. The list
  cannot cover every brand.
- For other complaints the AI is told not to guess and to point to a doctor.

A clinic doctor should review `guide.py`, including the Bisaya wording, and read real replies before it is relied on.

- **Emergency words** (for example chest pain, trouble breathing, self-harm) are not sent to the AI. A fixed
  message shows 911 and, for self-harm, the NCMH Crisis Hotline. After self-harm words the AI stays out of that
  chat. Matching is by keyword, so it misses other wordings and can warn when not needed. Check the numbers
  before use.
- **Request a Doctor** puts the chat in the staff **Doctor Requests** tab. The AI stops replying. A doctor,
  nurse or admin can reply; each message shows who wrote it, and admin replies say **not a doctor**. Staff cannot see a chat before it is requested.
- The clinic is **not** alerted by emergency words alone, only by the request button or a later message.
- Messages appear within a few seconds while the page is open. Device notifications, email and SMS are optional (see below).
- **Provider terms:** Groq's agreement says its AI services should not be used for medical advice (section 4.3,
  https://console.groq.com/docs/legal/services-agreement). Use Health Chat as a demonstration only. Real use needs
  a provider whose terms allow it, a clinician's review of the instructions above, and your Data Protection Officer.
- The free request limit is shared with the prescription reader. Each patient is limited to 40 messages an hour.

**Chat menu.** The **⋯** button on the patient's Health Chat has **End Chat** (the ended conversation stays on
screen) and **Request New Chat** (ends this one and opens a blank chat).

## Consultations, medicines, announcements, statistics, alerts, My data

- **Consultations** (`/consultations`): a doctor or nurse records a visit from a patient's page or **New consultation**: reason for the visit, vital signs (blood pressure, temperature, pulse, breathing, oxygen, weight, height; BMI is worked out), diagnosis, treatment, advice and a return date. Up to 3 medicines can be given in the same step. Vitals are range-checked, typed text is kept if a field is wrong, and a double click does not save twice. The author or any doctor can edit. Patients see only their own consultations. Staff views of a record are written to the activity log.
- **Medicines** (`/medicines`): stock list with a "warn me at" level. Add, restock, correct (with a reason) and retire. Giving a medicine takes it from the stock in the same transaction as the visit, never below zero, and can be undone. Every change is kept in the stock history.
- **Announcements** (`/announcements`): admin, doctor and nurse post notices for everyone, patients or staff, with an optional pin, an end date and an optional bell notification. They appear on the home page and dashboard. Limit: 10 posts an hour.
- **Statistics** (`/statistics`, admin, doctor, nurse): counts only, no names. Pick a date range (default last 30 days), see the last 6 months, top diagnoses, courses, purposes and medicines, and low stock.
- **Alerts** (`/admin/alerts`, and "Needs attention" on the dashboard): the admin sees security alerts (many failed sign-ins, repeated wrong codes, many records opened in an hour, refused uploads, exports, new clinic accounts, no or old backup, missing privacy details). Doctors and nurses see only work alerts (requests waiting too long, medicine low or finished, patients due back today).
- **My data** (Account, My data): any user can download their data as a zip (needs the password, 3 per hour) and erase their personal data (type ERASE, tick the box, enter the password). Erasing removes the profile, chats, prescriptions and laboratory uploads, and signs the account out. The clinic keeps consultations, certificates, e-Rx, attendance and logs under "Erased account". Admin can also erase a patient account from Users, Edit.
  - To remove those kept records after the retention period, run `flask purge-erased --years 5 --dry-run`, then again without `--dry-run`. Ask the Data Protection Officer which period applies before running it.

The new tables (`visits`, `medicines`, `dispenses`, `stock_log`, `announcements`) and the `erased_at` column are created automatically on start, locally and in Supabase (`supabase/schema.sql`).

## Email check, backups, status page, health record, printing, reports

- **Email check at sign-up.** When the portal can send email, a new student, instructor or staff account gets a link
  (good for 24 hours) and sees only the "Check your email" page until it is opened. They can resend the link (3 an
  hour) or correct a mistyped address. Accounts that existed before, accounts the administrator creates and portals
  without email are treated as confirmed, so nobody is locked out. The administrator can press "Mark email as
  confirmed" on a person's edit page.
- **Automatic backups.** The portal makes one backup zip a day by itself (when the newest is older than 23 hours) and
  keeps the newest 14 (`PORTAL_BACKUP_KEEP=30` to keep more). Set `PORTAL_NO_SCHEDULER=1` to switch the built-in
  scheduler off, for example when a hosting service runs `flask --app app backup` for you. In cloud mode only the
  uploaded files are zipped; use the Supabase dashboard for the database.
- **Upload clean-up.** Files that no laboratory or prescription record uses and that are over 7 days old are removed
  once a month, together with expired reset links and old sessions. Run it yourself with
  `flask --app app clean-uploads --dry-run` (count only) or without `--dry-run`.
- **System status** (`/admin/status`, administrator only). One page that says in plain words whether the database
  answers and passes its integrity check, whether backups are recent, how much disk is left, whether the AI reader,
  email, SMS and virus scan are set up, how many staff have two-factor sign-in, and whether the privacy details are
  filled in. It has buttons for "Back up now", "Clean up unused files" and a password-protected backup download.
- **Health record** (`/record` for patients, "Health record" on a person's page for the clinic). One timeline of
  consultations, e-Prescriptions, certificates, laboratory results, shared prescription uploads and attendance, with
  a summary (last visit, latest vitals and BMI, next follow-up). It prints cleanly ("Print or save as PDF"). The
  clinic sees a prescription upload only after the patient shares it. Each time the clinic opens one it is logged.
- **Printing.** Pages have a print layout (no menus or buttons, black on white). e-Prescriptions print from the page;
  the certificate button opens the official PDF in a new tab so the browser's print dialog prints the real document.
- **Report a problem.** The footer link sends a note (up to 1,000 letters, 5 an hour) with the page the person was on.
  Administrators get a bell notification and handle the notes on **Problem reports** (`/admin/problems`). Erasing an
  account removes that person's notes.


### Measuring the AI reader properly

The AI accuracy report (`/evaluation`) shows how closely the AI matched what the doctor says the prescription really
is, as character error rate (CER) and word error rate (WER), plus how many readings were close enough to be useful.
It refuses to sound confident until it has 30 samples. **Download as spreadsheet (CSV)** gives one line per checked
prescription with no names.

A sample is added each time a doctor types what the prescription really says in the "transcription" box while
verifying it. To get a real number for the thesis:

1. Collect at least 30 real prescriptions (with the patients' permission; remove names if you can).
2. Have a doctor type each one exactly as written (abbreviations too).
3. Either enter them through the normal verify screen, or do it offline: put each photo next to its text file in a
   folder (`rx01.png` and `rx01.txt`) and run `flask --app app benchmark FOLDER --out results.csv`.
4. Quote the mean and median CER, the share "within 10%", and the sample size.

### Where the code lives

`app.py` builds the app, the database schema and the shared helpers. Pages are in their own files: `submissions.py`
(laboratory, prescriptions, certificates, history), `people.py` (account, ID card, scanner, attendance, home),
`clinic.py` (consultations, medicines), `record.py`, `reports.py`, `evaluation.py`, `maintenance.py`,
and more. `cli.py` holds the `flask --app app ...` commands. Shared constants are in `settings.py`.

## Statuses

Every submission is **Pending**, **Wrong Prescription** (shown as **Wrong Submission** on Laboratory
Results and Medical Certificates) or **Completed**.

Medical Certificates need **Status Notes / Remarks** for every status change (including revoking). Laboratory
Result notes are optional. Prescriptions have no notes field.

| Change | Who |
|---|---|
| Pending, Wrong | admin, nurse, doctor |
| Completed: closed by the office (shared Prescription or Laboratory Result) | admin |
| Completed: prescription | nurse or doctor, from the medicine form |
| Completed: Laboratory Result | nurse or doctor |
| Completed: Medical Certificate, with PDF | doctor (validity date; password only when adding the e-signature) |
| Completed: Medical Certificate, closed without PDF | admin |

An issued certificate cannot be reset; the doctor revokes it. A PDF issued without an e-signature says
**Not digitally signed**, and the public verification page shows **Digital signature: No**.

An admin's **Completed** closes the item without a clinical check and releases no unchecked medicines. The
pages do not label it differently, so a patient sees **Completed** on a Laboratory Result that no doctor has
reviewed. It also leaves the Pending list, so use the **Completed** tab to find items still to be reviewed.

## Landing page

Visitors who are not signed in see a public landing page at `/`, with **Sign in** and **Create an account**.
Signed-in people see their own home page there. The text is in `templates/landing.html`, the look and
animation in `static/landing.css`. Animation is off for people who ask their device for reduced motion.
It states that emergencies go to 911 and that AI input leaves the university: have the clinic confirm
the wording.

## Notifications and the unread dots

- The bell sits before **Account** (in the top bar for patients on phones). It shows when there are unread notifications and refreshes about every 20 seconds.
- Staff are told about new submissions and status changes; patients about changes to their own items;
  admins about profile changes; users about admin account edits and clinic time in/out.
- Inside the page, unread is a plain yellow dot. The number of unread notifications appears only in the
  browser tab title, for example `(3) Dashboard`, and on the installed app's taskbar icon where the
  browser supports it. Dots show on the bell (unread notifications), on each
  navigation tab and tile (items not opened), and beside each item in lists (updates not opened). Items stay
  marked until that person opens them. **Not opened** in each category tab lists them. Marking notifications
  read clears the bell only.
- Every signed-in page except Home / Dashboard has a **← Back** button that goes to the page one level up.
- Shown in the app. People can also opt in to device notifications, email or SMS alerts (see below).

## Look and feel

- **Logo.** The DOrSU Health Services Unit logo (ask the office before publishing) in `static/` (`logo.png`, `favicon.png`, `touch-icon.png`) is used in the menu, the sign-in
  pages, the browser tab, the QR ID card and the certificate check page.
- **Colours and type.** Royal blue and gold from the university seal; green is kept for Completed and Valid. The DM Sans font is stored in `static/fonts` (licence in
  `OFL.txt`), so the pages look the same offline and nothing is loaded from other websites.
- **Layout.** A side menu on computers; on phones, patients get a bottom bar and staff get a **Menu** button.
- **Uploads.** Click or drag a file onto the upload box (phones: tap it). Pictures show a small preview.
- **Chat.** On a computer, **Enter** sends and **Shift+Enter** starts a new line. On phones Enter still starts
  a new line.
- **Motion.** Page cross-fades and the moving wave switch off when the device asks for reduced motion. Newer
  browsers show the cross-fade; older ones just change page.

## Reviewing a prescription

Clinic staff compare the AI draft of a shared prescription with the photo, correct or complete it, then
press one button: **Completed** releases it to the patient as checked by that person; **Pending** keeps the
edits hidden; **Wrong Prescription** tells the patient. Edited fields are highlighted, the
original reading is kept, and every save is listed under **Revision history**.

## e-Prescriptions (written by the clinic doctor)

Separate from the AI reader. The doctor opens the patient (QR scanner, or a link to their page), chooses
**Write e-Prescription**, adds up to 8 medicines and types their password. The patient gets a notification,
finds it under **e-Prescription** in their own menu (separate from the **AI Reader**) and downloads it as a PNG or PDF. The QR code shows whether it is genuine,
valid, expired or cancelled. Doctors and the administrator can issue or cancel one; nurses can only view.
A prescription is never edited: cancel it and write a new one.

The administrator and the doctors both have **Create Prescription** on the dashboard: choose the patient, enter
the medicines, type your password and press **Publish**. It is valid at once. Nobody else has to sign it, and
the patient is notified and can download it. The administrator's prescription shows "Administrator" instead of a
license number. The administrator or a doctor can cancel one with a reason and their password.

Patients download it as a **PNG picture** (like the clinic ID) or as a PDF. The verification page that the QR code opens has the same look as the PNG (without age, sex and allergies, since anyone with the code can open it), and shows
whether it is genuine, valid, expired or cancelled.

Before real use, have the university physician confirm that this form and an electronic signature are
acceptable to pharmacies. The PTR number is left blank to be written by hand, and it is not for dangerous drugs.

## Two-factor sign-in (admin, doctor, nurse)

After the password, these accounts type a 6-digit code from an authenticator app (Google Authenticator,
Microsoft Authenticator or similar). It works without internet on the phone and costs nothing.

- **First sign-in:** scan the QR code with the app, then type the code. The portal then shows **8 recovery
  codes, once**. Print them or write them down. Each works one time if the phone is lost.
- Whoever knows the password sets up the phone first, so staff should do this **right away**.
- Keep the date and time on the server computer and the phone on **automatic**, or codes are refused.
- Under **Account** you can make new recovery codes or move to another phone.
- A doctor or nurse who lost both phone and codes: the administrator uses **Reset two-factor sign-in** on that
  person's account page. For an administrator account, run this on the server:
  `flask --app app reset-2fa --email their@email`

Students, instructors and staff (patients) sign in with the password only.

## Email: forgot password and alerts

Both stay off until you give the portal a mailbox to send from. For Gmail, turn on 2-Step Verification
and make an [app password](https://support.google.com/accounts/answer/185833), then:

    flask --app app set-email
    flask --app app test-email --to your-own-address

The password is typed hidden and saved in `instance/mail.env`. Do not share that file.

- **Forgot password** (link on the sign-in page): sends a link that works once, for 30 minutes. The page
  gives the same answer whether or not the email has an account. Using the link signs that account out
  everywhere. Two-factor sign-in still applies afterwards. Until email is set up, the page says to ask
  the administrator.
- Links use `PORTAL_BASE_URL`, or else the address the person is using. A link made for `127.0.0.1` opens
  only on the server computer.

## Notifications on phones and computers (free)

Under **Account → Notifications on this device**, press **Turn on notifications**, allow it, then
**Send a test**. A notification then appears for each new update, also while the portal is closed.

- Run `pip install -r requirements.txt` first (it needs `cryptography`). There is no key to set up.
- Needs **HTTPS**, or `localhost` on the same computer. The server needs internet access.
- When online, set `PORTAL_BASE_URL` to the portal's `https://` address.
- **iPhone:** iOS 16.4 or newer. Add the portal to the Home Screen, open it from there, then turn it on.
- Each person turns it on separately on each device.
- **Privacy:** the message that passes through Google, Apple, Mozilla or Microsoft is empty. The words on
  the device are fixed and carry no name or health detail. The service can still see that a device
  received something, and when.
- At most one a minute per person. Signing out turns it off for that device. A timed-out session does not.
  Changing the password turns it off on other devices.
- The signing key comes from `secret.key`. If that file changes, turn notifications off and on again.
- The words are in `static/sw.js`.

## SMS notifications (optional, paid)

Text messages go through [Semaphore](https://api.semaphore.co/docs), a Philippine SMS service. You need your
own account with credits.

    flask --app app set-sms
    flask --app app test-sms --to 09XXXXXXXXX      (uses one credit)

**Alerts are opt-in:** each person ticks email or SMS under **Account → Alerts**. SMS needs a valid
Philippine mobile number. An alert only says there is a new update and to sign in. It carries **no names,
ID numbers or health information**. At most one email in 10 minutes, and one text an hour and five a day,
per person. A message that fails to send is only logged on the server and is not retried.
Email addresses, mobile numbers and message texts go to the mail and SMS providers.

## University records (checking ID numbers)

There is **no live link to a university system**. The administrator opens **University records** and imports
a CSV file from the Registrar:

    id_number,last_name,role,birthdate
    2026-0001,Dela Cruz,student,2006-03-31

`id_number` and `last_name` are required; `role` (student, instructor, staff) and `birthdate` (YYYY-MM-DD)
are optional. While a list is loaded, sign-up needs an ID number in the list with a matching surname
(and role and birth date, when given). Matched accounts show **ID matched** and cannot change their own name.
Importing again replaces the whole list. Existing accounts are not removed; the page lists those that do
not match. With no list loaded, sign-up is not checked.

This is not proof of identity: someone who knows another person's ID number and surname can still register.
Including `birthdate` makes that harder. Use only made-up rows until your Data Protection Officer approves.

## Virus scan of uploads

Uploads are checked on the server computer. Files are not sent to an online scanning service.

1. PDFs with scripts, attached files or a password are refused. This is a filter, not a full PDF reader.
2. Every upload goes to the computer's antivirus: ClamAV if installed, otherwise Microsoft Defender on
   Windows.

Check which one works:

    python virusscan.py
    python virusscan.py path\to\file.pdf

If it says the scanner did not answer, try a terminal opened with **Run as administrator**, or install
ClamAV. If no scanner answers, uploads are still **accepted unscanned** (after the PDF check). To refuse
them instead, set `PORTAL_SCANNER=require` (PowerShell: `$env:PORTAL_SCANNER = "require"`).

## Using it on a phone

The website fits phone screens and can be installed as an app (home-screen icon, no app store). It needs
internet or network access to the server: only an offline notice is saved on the phone, never records.
Installing needs **HTTPS** (or `localhost` on the same computer).

- Android (Chrome): menu → **Add to Home screen** / **Install app**, or the button under **Account**.
- iPhone (Safari): **Share** → **Add to Home Screen**.

**Demo on a real phone, made-up data only.** A
[Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) gives a
temporary public HTTPS address. Cloudflare says it is for testing only. Anyone who has the address can open
the portal, and the traffic passes through Cloudflare. Install `cloudflared`, then in one window:

    cloudflared tunnel --url http://127.0.0.1:5000

In a second PowerShell window, using the address it printed:

    $env:PORTAL_BASE_URL = "https://your-words.trycloudflare.com"
    $env:PORTAL_HTTPS = "1"
    $env:PORTAL_PROXY = "1"
    python app.py

**Shortcut for a pilot test:** `.\start-pilot.ps1` does all of the above in one step (after
`winget install --id Cloudflare.cloudflared`). It uses its own empty `instance-pilot` data folder, not the real
database, and prints the link to share. Testers must use made-up data only. It was not run on Windows in testing.

Open that address on the phone. It changes every time, so an installed demo app stops working afterwards.
Close both windows when done. Do not issue certificates you intend to keep during a demo, because their QR
codes would carry the temporary address. This tunnel setup was not run in testing.

## Admin side

- **Dashboard:** a separate block for each category with its counts and the items waiting longest, then recent activity.
- **Prescription**, **Laboratory Result**, **Medical Certificate:** one tab each in the navigation, with its own
  status tabs, search, numbered circles and CSV export. Categories are never mixed in one list.
- **Activity log**, and **Users** (search, edit, reset password, disable).

Admin can **correct the AI reading** of a shared prescription until a nurse or doctor has reviewed it. The patient
sees the correction marked *not yet checked*.

Admin can view medical records but cannot verify medicines, give medical feedback or sign certificates.
Give admin accounts only to authorised staff.

## QR ID and attendance

- Each person's **Account** page has their ID card and QR code, downloadable as the same picture (PNG) or a PDF.
- The QR ID is issued once per account and cannot be replaced. If a card is lost or copied, staff should
  compare the photo and a university ID at the desk; the admin can disable the account.
- Admin, doctor and nurse use **QR scanner** (camera, handheld USB scanner, photo, or typed ID number),
  then record time in or out. **Attendance** lists each day and downloads CSV.
- The camera works on `http://127.0.0.1` or over **HTTPS** only. Phones on the network need HTTPS.
- ID numbers are typed by the person at registration and are not checked against university records.
  Staff should compare the photo and a university ID.

## Speed and deployment

- Run `pip install -r requirements.txt` once more: `python app.py` now serves the site with
  `waitress` (8 requests at the same time). Without it, the basic development server is used.
  Waitress does not print a line for every request.
- Long lists come in pages of 50, with Previous and Next.
- With the local database you will see `portal.db-wal` and `portal.db-shm` beside `portal.db`.
  Stop the server before copying the `instance` folder.
- With a cloud database that already exists, the new indexes are added when the app starts.
- Host the app close to the database (every query is a round trip to it).
- Virus scanning adds time to each upload. `clamdscan` is much faster than `clamscan`.
- Behind your own HTTPS proxy on the same computer, set `PORTAL_PROXY=1`, `PORTAL_HTTPS=1`
  and `PORTAL_BASE_URL`.

The portal always keeps Philippine time (UTC+8), also on a server whose own clock is set to another
time zone, so nothing needs to be configured for that.

## Upgrading from the earlier version

Stop the server, back up the `instance` folder, then copy that folder into this one. Data is kept.
Run `pip install -r requirements.txt` again in case a package is new to you.
Prescriptions uploaded before sharing was added stay visible to the clinic.
Rejected and returned items become **Wrong**; verified, reviewed and approved items become **Completed**.
Existing QR codes stay the same.
After the security update everyone signs in once more. Existing passwords keep working.
Admin, doctor and nurse accounts are asked to set up two-factor sign-in at their next sign-in.
With the cloud database, run `supabase/schema.sql` again in the SQL Editor to add the new columns and
tables (already done for the **dorsu-health-portal** project).

## First-time setup

1. Sign in as the administrator and add the doctor (with license number) and nurse accounts.
2. The doctor signs in and changes the password. A PNG under **My signature** is optional.
3. Students, instructors and staff register themselves.

## Who can do what

| Action | Patient | Nurse | Doctor | Admin |
|---|---|---|---|---|
| Upload Prescriptions and Laboratory Results, request Medical Certificates | yes | | | |
| View medical records | own only | all* | all* | all* (view only) |
| Complete prescription scans | | yes | yes | |
| Give Laboratory Result feedback; sign or revoke Medical Certificates | | | yes | |
| Manage accounts and see the activity log | | | | yes |
| Change submission status (see Statuses) | | yes | yes | yes |
| Scan QR IDs and record attendance | | yes | yes | yes |
| Edit own personal information | yes | yes | yes | yes |

\* Prescriptions only after the patient shares them.

## How the paper maps to the system

| Paper | Where |
|---|---|
| Image enhancement, deskewing | `recognition.py: preprocess` |
| Recognition and local/international drug matching | `recognition.py`, `data/drugs.csv` |
| Accounts, Laboratory Result uploads, feedback, history | `app.py` |
| E-signed certificates | `certificates.py` |
| QR verification (Recommendation 4) | certificate PDF and `/verify/...` |
| CER, WER, turnaround time | **Reports** page |
| System Usability Scale | removed from the system; run it as a separate questionnaire |

## Security

**Sign-in**
- Passwords are stored as salted `scrypt` hashes, never as text.
- New passwords need 12 to 128 characters. Very common ones, and ones containing the name, email or ID
  number, are refused. No symbol or capital-letter rules. Older passwords keep working until changed.
- After wrong sign-ins the portal pauses for 15 minutes: 5 for one email from one computer, 15 for one
  email from anywhere, 40 from one computer. Someone could use this to pause another person's sign-in
  for 15 minutes. The pause is saved in the database and shows a countdown: leaving the page, clearing
  cookies or restarting the server does not end it. A browser that was paused waits the full time for every
  account. A password reset by the administrator or by email lifts the pause for that account.
- Asking again for your password (password or email change, signing a certificate) allows 5 wrong tries.
- Admin, doctor and nurse accounts also need an authenticator code (see Two-factor sign-in).
- Sign-out ends the session on the server, so a copied cookie stops working. Changing your password signs
  out your other devices. A password reset or disabling an account signs that person out everywhere.
- A session ends after 30 minutes without use, and after 12 hours in any case.

**Forms, pages and files**
- Every form carries a hidden token, so another website cannot submit it for you.
- Each page and record checks who is asking. Database queries use parameters, and typed text is
  displayed as text, never run as code.
- Browser rules (Content-Security-Policy and others) block outside scripts, framing and form hijacking.
- Only PDF, JPG and PNG are accepted (10 MB). Pictures are rewritten, which removes camera location and
  other hidden data. PDFs are stored as uploaded. Uploads are checked as described under Virus scan; files
  uploaded earlier are not rewritten or rescanned.
- Per hour: 20 submissions per person, 40 Health Chat messages and 5 doctor requests per person,
  30 new accounts per computer.
- If a patient edits their name, the doctor sees a notice on the certificate page before signing.
  People can still edit their own name, so staff should compare it with a university ID.
- Staff history screens leave out a prescription's entries until its owner shares it.
- Sign-ins, failed sign-ins, record views and exports appear in the **Activity log**.

**Addresses the portal answers to**

Only `localhost` and `127.0.0.1`, plus the address in `PORTAL_BASE_URL`. To use another name or a
network address, list it in `PORTAL_HOSTS` (comma separated, no port), for example in PowerShell:

    $env:PORTAL_HOSTS = "192.168.1.20"

| Setting | Use |
|---|---|
| `PORTAL_HTTPS=1` | The site is served over HTTPS: secure cookie and HSTS. Leave unset on plain HTTP, or sign-in will not work. |
| `PORTAL_BASE_URL` | Public address, used in QR codes and accepted as a host name. |
| `PORTAL_HOSTS` | Extra host names or IP addresses to accept. |
| `PORTAL_PROXY=1` | Set only behind your own reverse proxy, so attempt limits see each visitor's real address. |

**Not included:** two-factor sign-in for patients, a forced change of temporary passwords, and
encryption of the stored data.

## Limitations (read before using or defending this)

- **The hosted AI was not called in testing.** No API key was available, so tests used a stand-in that mimics
  the interface. Run `python ai_check.py` with your key before relying on it. Accuracy on handwriting is unmeasured.
- The basic reader (Tesseract) is for printed text and does poorly on handwriting.
- The AI is a general-purpose model, **not** one you trained on pharmaceutical data.
- **Drug list:** a small starter list written for this prototype. A pharmacist must check it and
  extend it, for example from the Philippine National Formulary and FDA Philippines records.
- A wrong reading can look confident, and patients see the AI reading before any clinician checks it, and sharing for a check is optional. State this
  safety risk in your study.
- ISO/IEC 25010 ratings are not collected by the system; use your own instrument.
- E-signature here means a signature image plus a server-side tamper seal and QR check. It is
  not a certificate-based (PKI) digital signature.
- **The Supabase connection was not run from the portal in testing.** The tables were created and checked in
  the Supabase project, and the portal was tried against a local PostgreSQL server with a stand-in for the
  `psycopg` driver. `python database.py` tests the real connection on your computer.
- **Not tried for real:** sending email or SMS, Microsoft Defender or ClamAV on Windows, installing on a
  phone. Tests used stand-ins or a desktop browser. Use the test commands above on your own computer.
- Not included: a live connection to university systems (CSV import only), a native app-store app.
- Device notifications were tested with a stand-in for the push service, not on a real phone or browser
  service.

## Before real patient data

- Serve over HTTPS with a production server (for example `waitress` or `gunicorn`) behind a
  reverse proxy. Set `PORTAL_HTTPS=1` and `PORTAL_BASE_URL=https://your-address`. The QR code
  uses that address, so set it before issuing certificates. Behind the proxy also set `PORTAL_PROXY=1`.
- Have every clinic account set up two-factor sign-in, and set `PORTAL_SCANNER=require`.
- With the cloud database, records leave the university's computer. Settle the agreement with the provider,
  backups and who can open the Supabase account.
- Attempt limits are kept in memory, per server process.
- Import the Registrar's list. Without it registration is open to any ID number, and even with it the
  check is not proof of identity.
- Replace any API key that has been shared in a chat or message.
- Files and any local database in `instance/` are **not encrypted**. Use disk encryption, restrict access
  and back it up. Keep `instance/secret.key` safe: if it changes, old certificates fail to verify.
- Have your Data Protection Officer review consent wording, retention and access (RA 10173).
- Get an independent security review.

## Tests

    python -m unittest discover -s tests

The tests use throwaway local files and ignore the cloud setting.


## Privacy Notice and the Data Protection Officer

The public Privacy Notice is at `/privacy` and is linked from the footer and the sign-up consent. Its text is a draft for the
university's Data Protection Officer (DPO) to review and approve. Set these on the server (`.env` or the host's settings)
so the page shows them: `PORTAL_DPO_NAME`, `PORTAL_DPO_EMAIL` and `PORTAL_RETENTION` (one sentence about how long records
are kept, e.g. "Clinic records are kept for five years after the last visit.").

## Backups and health check

`flask --app app backup` saves one dated zip (the database and every uploaded file) in a `backups` folder. Run it every
day and copy the zip to another computer or drive; it holds health records, so keep it private. With the Supabase
cloud database, use the Supabase dashboard for backups instead.

`/healthz` answers `ok` (200) when the database works and 503 when it does not. Point an uptime monitor at it.
