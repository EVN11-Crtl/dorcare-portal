(() => {
  const url = document.body.dataset.alarm;
  if (!url) return;
  const csrf = (document.querySelector('meta[name="csrf"]') || {}).content || "";
  const KEY = "kalinga-sound";
  const store = {
    get() { try { return localStorage.getItem(KEY) !== "off"; } catch (e) { return true; } },
    set(on) { try { localStorage.setItem(KEY, on ? "on" : "off"); } catch (e) {} }
  };

  let audio = null;
  let unlocked = false;
  let ringing = null;
  let overlay = null;
  let beat = 0;
  let flash = 0;
  let timer = 0;
  let current = [];
  const baseTitle = document.title;

  const context = () => {
    if (!audio) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      try { audio = new Ctx(); } catch (e) { return null; }
    }
    if (audio.state === "suspended") audio.resume().catch(() => {});
    return audio;
  };

  const unlock = () => {
    const ctx = context();
    if (ctx && ctx.state === "running") {
      unlocked = true;
      const hint = document.getElementById("alarm-hint");
      if (hint) hint.hidden = true;
    }
  };
  ["pointerdown", "keydown", "touchstart"].forEach(name => document.addEventListener(name, unlock, { passive: true }));

  const beep = (at, freq, length) => {
    const ctx = audio;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(0.35, at + 0.03);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
    osc.connect(gain).connect(ctx.destination);
    osc.start(at);
    osc.stop(at + length + 0.05);
  };

  const chime = () => {
    if (!store.get()) return;
    const ctx = context();
    if (!ctx || ctx.state !== "running") return;
    const t = ctx.currentTime + 0.05;
    beep(t, 880, 0.22); beep(t + 0.3, 1100, 0.22); beep(t + 0.6, 880, 0.22); beep(t + 0.9, 1100, 0.3);
  };

  const ring = () => {
    chime();
    if (navigator.vibrate && navigator.userActivation && navigator.userActivation.hasBeenActive) navigator.vibrate([400, 200, 400, 200, 400]);
  };

  const stopRinging = () => {
    clearInterval(beat); clearInterval(flash);
    beat = flash = 0;
    document.title = baseTitle;
    if (navigator.vibrate && navigator.userActivation && navigator.userActivation.hasBeenActive) navigator.vibrate(0);
  };

  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };

  const send = async (id, action, minutes) => {
    const body = new FormData();
    body.append("csrf", csrf);
    body.append("action", action);
    if (minutes) body.append("minutes", String(minutes));
    const resp = await fetch(`/reminders/doses/${id}/answer`, {
      method: "POST", body, credentials: "same-origin", headers: { "X-Requested-With": "fetch" }
    });
    if (!resp.ok) throw new Error("failed");
    return resp.json();
  };

  const close = () => {
    if (overlay) { overlay.remove(); overlay = null; }
    ringing = null;
    stopRinging();
    document.body.classList.remove("alarming");
  };

  const answer = async (alarm, action, minutes, buttons) => {
    buttons.forEach(b => { b.disabled = true; });
    try {
      const result = await send(alarm.id, action, minutes);
      close();
      const note = document.getElementById("alarm-done");
      if (note) { note.textContent = result.message; note.hidden = false; setTimeout(() => { note.hidden = true; }, 6000); }
      if (document.querySelector(".doselist")) location.reload(); else poll();
    } catch (e) {
      buttons.forEach(b => { b.disabled = false; });
      const err = overlay && overlay.querySelector(".alarm-error");
      if (err) { err.textContent = "Could not save. Check your internet and try again."; err.hidden = false; }
    }
  };

  const show = (alarms) => {
    const alarm = alarms[0];
    if (ringing === alarm.id && overlay) {
      const more = overlay.querySelector(".alarm-more");
      more.textContent = alarms.length > 1 ? `${alarms.length - 1} more medicine${alarms.length > 2 ? "s" : ""} after this one` : "";
      return;
    }
    close();
    ringing = alarm.id;
    overlay = make("div", "alarm");
    overlay.setAttribute("role", "alertdialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-labelledby", "alarm-title");
    const card = make("div", "alarm-card");
    const asked = !!alarm.asked_by;
    card.append(make("p", "alarm-kicker", asked ? `${alarm.asked_by} is checking on you` : (alarm.late ? "You may have missed this" : "Time to take your medicine")));
    card.append(make("p", "alarm-time", alarm.time));
    const title = make("h2", "", `${alarm.medicine}${alarm.dosage ? " " + alarm.dosage : ""}`);
    title.id = "alarm-title";
    card.append(title);
    if (alarm.amount) card.append(make("p", "alarm-amount", `Take ${alarm.amount}`));
    const extra = [alarm.meal, alarm.instructions].filter(Boolean).join(" · ");
    if (extra) card.append(make("p", "alarm-extra", extra));
    if (asked) card.append(make("p", "alarm-extra", alarm.note ? `Message: ${alarm.note}` : "Did you take it already?"));
    const actions = make("div", "alarm-actions");
    const buttons = [];
    const add = (text, cls, fn) => {
      const b = make("button", cls, text);
      b.type = "button";
      b.addEventListener("click", () => { unlock(); fn(buttons); });
      buttons.push(b); actions.append(b);
      return b;
    };
    const first = add(asked ? "Yes, I took it" : "I took it", "big", (bs) => answer(alarm, "taken", 0, bs));
    if (asked) {
      add("Not yet", "secondary big", (bs) => answer(alarm, "notyet", 0, bs));
    } else {
      add("Remind me in 10 minutes", "secondary big", (bs) => answer(alarm, "snooze", 10, bs));
      add("Skip this dose", "secondary big", (bs) => answer(alarm, "skipped", 0, bs));
    }
    card.append(actions);
    card.append(make("p", "alarm-error", ""));
    card.querySelector(".alarm-error").hidden = true;
    card.append(make("p", "alarm-more", alarms.length > 1 ? `${alarms.length - 1} more medicine${alarms.length > 2 ? "s" : ""} after this one` : ""));
    const hint = make("button", "linklike", "Tap here to turn on the alarm sound");
    hint.type = "button"; hint.id = "alarm-hint"; hint.hidden = unlocked || !store.get();
    hint.addEventListener("click", () => { unlock(); ring(); });
    card.append(hint);
    overlay.append(card);
    document.body.append(overlay);
    document.body.classList.add("alarming");
    first.focus();
    unlock();
    ring();
    beat = setInterval(ring, 6000);
    let on = false;
    flash = setInterval(() => { on = !on; document.title = on ? "⏰ Time for your medicine" : baseTitle; }, 1000);
    if (document.hidden && "Notification" in window && Notification.permission === "granted") {
      try { new Notification("Kalinga", { body: "It is time to take your medicine.", tag: "kalinga-dose", icon: "/static/icon-192.png" }); } catch (e) {}
    }
  };

  const poll = async () => {
    clearTimeout(timer);
    let wait = 40000;
    try {
      const resp = await fetch(url, { cache: "no-store", credentials: "same-origin" });
      if (resp.status === 401 || resp.status === 403) return;
      if (resp.ok) {
        const data = await resp.json();
        current = data.alarms || [];
        wait = Math.max(15, data.every || 40) * 1000;
        if (current.length) show(current); else close();
      }
    } catch (e) {}
    timer = setTimeout(poll, wait);
  };

  const card = document.querySelector("[data-soundcard]");
  if (card) {
    card.hidden = false;
    const toggle = card.querySelector("[data-sound-toggle]");
    const paint = () => { toggle.textContent = store.get() ? "Sound is on. Tap to turn off" : "Sound is off. Tap to turn on"; };
    toggle.addEventListener("click", () => { store.set(!store.get()); paint(); unlock(); });
    card.querySelector("[data-sound-test]").addEventListener("click", () => { unlock(); const was = store.get(); if (!was) store.set(true); chime(); if (!was) store.set(false); });
    paint();
  }

  const done = make("p", "flash", "");
  done.id = "alarm-done"; done.hidden = true; done.setAttribute("role", "status");
  const main = document.querySelector("main");
  if (main) main.prepend(done);

  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  window.addEventListener("focus", poll);
  poll();
})();
