"""One page that gathers a person's whole story with the clinic, newest first.

The clinic desk opens it from a person's page. A patient has the same page for themselves.
"""
import json

from flask import abort, g, render_template

import clock

LIMIT = 60  # per kind: a page, not an archive


def register(app, h):
    def build(uid, own):
        # a prescription photo reaches the clinic only after its owner shares it
        shared = "" if own else " AND shared_at IS NOT NULL"
        events = []
        for v in h.q("SELECT id, visited, complaint, diagnosis, followup FROM visits WHERE user_id=? "
                     f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            events.append({"when": v["visited"] or "", "kind": "Consultation", "title": v["complaint"],
                           "detail": ("Diagnosis: " + v["diagnosis"]) if v["diagnosis"] else "",
                           "url": ("consultation", {"vid": v["id"]}), "icon": "pulse"})
        for e in h.q("SELECT id, data, created, revoked_at FROM erx WHERE user_id=? "
                     f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            d = json.loads(e["data"])
            medicines = d.get("items") or d.get("medicines") or []
            state = "cancelled" if e["revoked_at"] else "expired" if d.get("valid_until", "9") < clock.today().isoformat() else "valid"
            events.append({"when": e["created"] or "", "kind": "e-Prescription", "title": d.get("number", f"#{e['id']}"),
                           "detail": f"{len(medicines)} medicine{'s' if len(medicines) != 1 else ''}",
                           "tag": state, "url": ("erx_view", {"rid": e["id"]}), "icon": "pen"})
        for c in h.q("SELECT id, purpose, stage, status, created FROM certs WHERE user_id=? "
                     f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            events.append({"when": c["created"] or "", "kind": "Medical Certificate", "title": c["purpose"] or "",
                           "detail": "", "tag": c["stage"], "url": ("cert", {"rid": c["id"]}), "icon": "cert"})
        for lab in h.q("SELECT id, test_type, stage, created FROM labs WHERE user_id=? "
                       f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            events.append({"when": lab["created"] or "", "kind": "Laboratory Result", "title": lab["test_type"] or "",
                           "detail": "", "tag": lab["stage"], "url": ("lab", {"rid": lab["id"]}), "icon": "flask"})
        for p in h.q(f"SELECT id, stage, created FROM prescriptions WHERE user_id=?{shared} "
                     f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            events.append({"when": p["created"] or "", "kind": "Prescription Upload", "title": f"#{p['id']}",
                           "detail": "", "tag": p["stage"], "url": ("prescription", {"rid": p["id"]}), "icon": "scan"})
        for a in h.q(f"SELECT id, purpose, time_in, time_out FROM attendance WHERE user_id=? "
                     f"ORDER BY id DESC LIMIT {LIMIT}", uid):
            events.append({"when": a["time_in"] or "", "kind": "Clinic visit", "title": a["purpose"] or "Visit",
                           "detail": "" if a["time_out"] else "still in the clinic", "url": None, "icon": "clock"})
        events.sort(key=lambda e: e["when"], reverse=True)
        return events[:150]

    def summary(uid):
        last = h.one("SELECT * FROM visits WHERE user_id=? ORDER BY id DESC LIMIT 1", uid)
        vitals = h.one("SELECT * FROM visits WHERE user_id=? AND (temp IS NOT NULL OR bp_sys IS NOT NULL OR pulse IS NOT NULL "
                       "OR weight IS NOT NULL) ORDER BY id DESC LIMIT 1", uid)
        bmi = None
        if vitals and vitals["weight"] and vitals["height"]:
            bmi = round(vitals["weight"] / ((vitals["height"] / 100) ** 2), 1)
        back = h.one("SELECT followup FROM visits WHERE user_id=? AND followup>=? ORDER BY followup LIMIT 1",
                     uid, clock.today().isoformat())
        counts = {"visits": h.one("SELECT COUNT(*) n FROM visits WHERE user_id=?", uid)["n"],
                  "erx": h.one("SELECT COUNT(*) n FROM erx WHERE user_id=? AND revoked_at IS NULL", uid)["n"]}
        return {"last": last, "vitals": vitals, "bmi": bmi, "back": back["followup"] if back else "", "counts": counts}

    @app.route("/people/<int:uid>/record")
    @h.need(*h.desk_roles)
    def person_record(uid):
        p = h.one("SELECT id, name, id_number, role, course, birthdate, sex, blood_type, allergies, emergency_name, "
                  "emergency_phone, phone, active FROM users WHERE id=? AND role IN (%s)" %
                  ",".join("?" * len(h.patient_roles)), uid, *h.patient_roles)
        if not p:
            abort(404)
        h.log(uid, "Health record viewed at the clinic desk")
        return render_template("record.html", p=p, own=False, events=build(uid, False), s=summary(uid))

    @app.route("/record")
    @h.need(*h.patient_roles)
    def my_record():
        p = h.one("SELECT id, name, id_number, role, course, birthdate, sex, blood_type, allergies, emergency_name, "
                  "emergency_phone, phone, active FROM users WHERE id=?", g.user["id"])
        return render_template("record.html", p=p, own=True, events=build(g.user["id"], True), s=summary(g.user["id"]))
