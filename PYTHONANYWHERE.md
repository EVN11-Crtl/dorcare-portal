# Putting the pilot online from a phone (PythonAnywhere, free)

Made-up data only. The free account gives a permanent address `https://YOURNAME.pythonanywhere.com`, keeps the data
on its disk, and does not sleep. Free accounts can only reach a short list of websites, so the AI reader (Groq/Cohere),
email and SMS will not work there. Everything else does.

1. Make a free "Beginner" account at pythonanywhere.com. Use the browser's **Desktop site** option on the phone.
2. **Files** tab → upload `dorsu-health-portal.zip` (into your home folder).
3. **Consoles** → start a **Bash** console and type:

       unzip -q dorsu-health-portal.zip
       cd dorsu-health-portal
       python3 -m venv ~/venv && source ~/venv/bin/activate
       pip install flask pillow opencv-python-headless requests cryptography numpy reportlab pytesseract psycopg[binary]

4. **Web** tab → **Add a new web app** → **Manual configuration** → pick the newest Python. Then set:
   - **Virtualenv:** `/home/YOURNAME/venv`
   - **Source code** and **Working directory:** `/home/YOURNAME/dorsu-health-portal`
5. On the Web tab open the **WSGI configuration file**, delete everything in it and paste this, changing YOURNAME and the
   two admin lines (pick your own password; do not share it in a chat):

       import os, sys
       path = "/home/YOURNAME/dorsu-health-portal"
       sys.path.insert(0, path)
       os.chdir(path)
       os.environ["PORTAL_BASE_URL"] = "https://YOURNAME.pythonanywhere.com"
       os.environ["PORTAL_HTTPS"] = "1"
       os.environ["PORTAL_PROXY"] = "1"
       os.environ["PORTAL_ADMIN_EMAIL"] = "pilot-admin@example.com"
       os.environ["PORTAL_ADMIN_PASSWORD"] = "CHOOSE-A-LONG-PASSWORD"
       from wsgi import application

6. **Web** tab → **Reload**. Open `https://YOURNAME.pythonanywhere.com`. Sign in as the admin (it asks you to set up
   two-factor with an authenticator app), then create the testers' accounts, or let them register.
7. After the admin exists, delete the two `PORTAL_ADMIN_...` lines from the WSGI file and reload.

Share the address with the testers. Check `https://YOURNAME.pythonanywhere.com/healthz` shows `ok`.
To switch it off, press **Disable** on the Web tab. This setup was not run on PythonAnywhere in testing.
