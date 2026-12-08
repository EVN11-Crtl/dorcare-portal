"""Less to download: pages and style sheets are compressed, and browsers keep the files that never change.

A file under static/ is linked with a short fingerprint of its contents (style.css?v=1a2b3c4d5e), so the
browser can keep it for a year and still gets the new one the moment the file changes.
"""
import gzip
import hashlib
import os

from flask import request

TEXT = {"text/html", "text/css", "text/javascript", "application/javascript", "application/json",
        "application/manifest+json", "image/svg+xml"}
YEAR, WEEK = 31536000, 604800
SMALLEST = 600  # bytes; below this compressing gains nothing


def register(app):
    fingerprints, packed = {}, {}

    def fingerprint(name):
        path = os.path.join(app.static_folder, name)
        try:
            changed = os.path.getmtime(path)
        except OSError:
            return None
        if fingerprints.get(name, (None,))[0] != changed:
            with open(path, "rb") as f:
                fingerprints[name] = changed, hashlib.sha256(f.read()).hexdigest()[:10]
        return fingerprints[name][1]

    @app.url_defaults
    def add_fingerprint(endpoint, values):
        name = values.get("filename", "")
        # not the fonts: the style sheet asks for them by their plain names, and both must match
        if endpoint == "static" and not name.startswith("fonts/"):
            mark = fingerprint(name)
            if mark:
                values.setdefault("v", mark)

    @app.after_request
    def lighten(resp):
        static = request.endpoint == "static"
        if static and resp.status_code in (200, 304):
            name = request.view_args["filename"]
            if request.args.get("v") and request.args["v"] == fingerprint(name):
                resp.headers["Cache-Control"] = f"public, max-age={YEAR}, immutable"
            elif name.startswith("fonts/") or name.endswith(".svg"):
                resp.headers["Cache-Control"] = f"public, max-age={WEEK}"
        if resp.status_code != 200 or resp.mimetype not in TEXT or "Content-Encoding" in resp.headers:
            return resp
        resp.vary.add("Accept-Encoding")
        # A page made for an address with ?words in it is sent as it is: when text someone else can choose
        # is compressed next to private text, the size can give the private text away (the BREACH attack).
        if not request.accept_encodings["gzip"] or (request.query_string and not static):
            return resp
        resp.direct_passthrough = False
        data = resp.get_data()
        if len(data) < SMALLEST:
            return resp
        etag = resp.get_etag()[0]
        if static and etag:
            small = packed.get((request.path, etag))
            if small is None:
                small = packed[request.path, etag] = gzip.compress(data, 9, mtime=0)
        else:
            small = gzip.compress(data, 5, mtime=0)
        resp.set_data(small)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers.pop("Accept-Ranges", None)
        if etag:
            resp.set_etag(etag, weak=True)  # the same file, packed differently
        return resp
