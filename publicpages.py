from flask import flash, g, make_response, redirect, render_template, request, send_from_directory, url_for

import clock

INDEXABLE = {"home", "privacy", "terms", "robots", "sitemap"}
COUNTED = {"home": "/", "login": "/login", "register": "/register", "privacy": "/privacy", "terms": "/terms"}
NOTICE = "kalinga_notice"
YEAR = 31536000
BOTS = ("bot", "crawl", "spider", "slurp", "preview", "monitor", "uptime", "curl", "python", "wget", "headless")
TRAP = "company_site"


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS page_views(day TEXT NOT NULL, path TEXT NOT NULL, "
                 "n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, path))")


def local(value):
    value = (value or "").strip()
    if value.startswith("/") and not value.startswith("//") and "\\" not in value and len(value) < 200 and value.isprintable():
        return value
    return "/"


def register(app, h):
    https = bool(app.config.get("SESSION_COOKIE_SECURE"))

    def site():
        return app.config["BASE_URL"] or request.url_root.rstrip("/")

    @app.context_processor
    def inject():
        return {"site_url": site, "notice_seen": bool(request.cookies.get(NOTICE)), "TRAP": TRAP}

    @app.before_request
    def upgrade_and_trap():
        if https and request.endpoint != "healthz":
            first = request.headers.get("X-Forwarded-Proto", "https").split(",")[0].strip().lower()
            if first == "http":
                target = (app.config["BASE_URL"] or "https://" + request.host) + request.full_path.rstrip("?")
                return redirect(target.replace("http://", "https://", 1), 301)
        if request.method == "POST" and request.endpoint in ("register", "forgot") and request.form.get(TRAP):
            flash("Done. If the details are right, you will receive what you asked for.")
            return redirect(url_for("login"))

    @app.after_request
    def count(resp):
        if (request.method == "GET" and resp.status_code == 200 and request.endpoint in COUNTED
                and resp.mimetype == "text/html" and not g.get("user")
                and not any(b in request.headers.get("User-Agent", "").lower() for b in BOTS)):
            try:
                h.run("INSERT INTO page_views(day,path,n) VALUES(?,?,1) "
                      "ON CONFLICT(day,path) DO UPDATE SET n=n+1", clock.today().isoformat(), COUNTED[request.endpoint])
            except Exception:
                try:
                    h.db().rollback()
                except Exception:
                    pass
        return resp

    @app.route("/terms")
    def terms():
        return render_template("terms.html")

    @app.route("/cookies/ok")
    def cookies_ok():
        resp = redirect(local(request.args.get("next")))
        resp.set_cookie(NOTICE, "1", max_age=YEAR, secure=https, httponly=True, samesite="Lax")
        return resp

    @app.route("/robots.txt")
    def robots():
        body = ("User-agent: *\nAllow: /$\nAllow: /privacy\nAllow: /terms\nAllow: /static/\nDisallow: /\n\n"
                f"Sitemap: {site()}/sitemap.xml\n")
        resp = make_response(body)
        resp.mimetype = "text/plain"
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @app.route("/sitemap.xml")
    def sitemap():
        paths = ["/", "/privacy", "/terms"]
        rows = "".join(f"<url><loc>{site()}{p}</loc></url>" for p in paths)
        body = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{rows}</urlset>'
        resp = make_response(body)
        resp.mimetype = "application/xml"
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @app.route("/favicon.ico")
    def favicon():
        resp = send_from_directory(app.static_folder, "favicon.ico", mimetype="image/x-icon")
        resp.headers["Cache-Control"] = "public, max-age=604800"
        return resp
