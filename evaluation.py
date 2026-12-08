"""The AI accuracy report page, and its numbers as a CSV file."""
import csv
import io

from flask import Response, g, render_template

import benchmark
import workflow


def register(app, h):
    def figures():
        rows = h.q("SELECT id, engine, cer, wer, LENGTH(truth) characters, reviewed FROM prescriptions "
                   "WHERE cer IS NOT NULL ORDER BY id")
        engines = h.q("SELECT engine, COUNT(cer) n, AVG(cer) cer, AVG(wer) wer FROM prescriptions "
                      "WHERE cer IS NOT NULL GROUP BY engine")
        return rows, engines

    @app.route("/evaluation")
    @h.need(*h.desk_roles)
    def evaluation():
        rows, engines = figures()
        ocr = benchmark.summarize([r["cer"] for r in rows], [r["wer"] for r in rows])
        turn = {workflow.NAMES[kind]: h.one(
                    f"SELECT AVG((julianday(reviewed)-julianday({start}))*24) h, COUNT(reviewed) n FROM {table}")
                for kind, table, start in (("prescription", "prescriptions", "COALESCE(shared_at, created)"),
                                           ("lab", "labs", "created"), ("certificate", "certs", "created"))}
        return render_template("evaluation.html", ocr=ocr, turn=turn, engines=engines, enough=benchmark.ENOUGH)

    @app.route("/evaluation/export.csv")
    @h.need(*h.desk_roles)
    def evaluation_export():
        """One line per checked prescription. No names or ID numbers: only the record number."""
        rows, _ = figures()
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["prescription", "reader", "cer_percent", "wer_percent", "characters_in_doctors_text", "checked"])
        for r in rows:
            w.writerow([r["id"], "AI" if r["engine"] == "ai" else "on-device", round(r["cer"] * 100, 1),
                        "" if r["wer"] is None else round(r["wer"] * 100, 1), r["characters"] or "", r["reviewed"] or ""])
        h.log(g.user["id"], "Downloaded the AI accuracy figures")
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=dorcare-ai-accuracy.csv"})
