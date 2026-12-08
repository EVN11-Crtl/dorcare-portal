"""Reads uploads in the background so nobody waits on a frozen page."""
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import ai_reader
import recognition

log = logging.getLogger("jobs")


class Reader:
    def __init__(self, connect, sync=False):
        self.connect, self.sync = connect, sync
        self.pool = ThreadPoolExecutor(max_workers=1)  # one model run at a time

    def submit(self, job, *args):
        if self.sync:
            job(*args)
        else:
            self.pool.submit(self._guarded, job, *args)

    def _guarded(self, job, *args):
        try:
            job(*args)
        except Exception:  # a pool thread that fails silently would leave the record "reading" for ever
            log.exception("A reading job failed")

    def save(self, sql, args):
        for attempt in (1, 2):  # the database may be busy for a moment; one more try
            con = self.connect()
            try:
                with con:
                    con.execute(sql, args)
                return
            except Exception:
                if attempt == 2:
                    raise
                log.warning("Saving a reading failed; trying once more")
                time.sleep(1)
            finally:
                con.close()

    def prescription(self, rid, path):
        # ai_note keeps the technical reason for diagnose.py; no page shows it
        result, engine, notes = None, "ocr", []
        try:
            try:
                result, engine = ai_reader.read_prescription(path), "ai"
            except ai_reader.AIError as error:
                log.warning("AI reading failed: %s", error)
                notes.append(str(error))
            except Exception as error:
                log.exception("AI reading failed")
                notes.append(f"Unexpected {type(error).__name__}; see the server window.")
            if result is None:
                try:
                    result = recognition.recognize(path)  # a draft for the clinic's editor only
                except Exception:
                    log.exception("recognition failed")
                    result = {"raw_text": "", "items": []}
                    notes.append("The printed-text reader also failed. Is Tesseract installed?")
            items = ai_reader.check_items(result["items"], engine)
        except Exception as error:
            log.exception("reading failed")
            result, items = {"raw_text": ""}, []
            notes.append(f"Reading stopped: {type(error).__name__}.")
        for position, item in enumerate(items):
            item["origin"] = position
        self.save("UPDATE prescriptions SET raw_text=?,draft=?,engine=?,ai_note=?,ai_state='done' "
                  "WHERE id=? AND status='pending' AND edited_at IS NULL",
                  (result["raw_text"], json.dumps(items), engine, " ".join(notes), rid))
