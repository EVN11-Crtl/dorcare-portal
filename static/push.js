// "Notifications on this device" on the Account page.
(function () {
  const card = document.getElementById("push");
  if (!card) return;
  const status = card.querySelector("[data-status]");
  const on = card.querySelector("[data-turn=on]");
  const off = card.querySelector("[data-turn=off]");
  const test = card.querySelector("[data-test]");

  const say = text => { status.textContent = text; };
  const show = isOn => {
    on.hidden = isOn;
    off.hidden = test.hidden = !isOn;
    say(isOn ? "On for this device." : "Off for this device.");
  };
  const post = async (path, data) => {
    const resp = await fetch(path, { method: "POST", body: new URLSearchParams({ csrf: card.dataset.csrf, ...data }) });
    if (resp.redirected) { location.reload(); throw new Error("signed out"); }
    const answer = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(answer.error || answer.message || "That did not work. Reload the page and try again.");
    return answer;
  };
  const key = Uint8Array.from(atob(card.dataset.key.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  const sameKey = sub => {
    const old = new Uint8Array(sub.options.applicationServerKey || []);
    return old.length === key.length && old.every((byte, i) => byte === key[i]);
  };

  const iphone = /iphone|ipad|ipod/i.test(navigator.userAgent);
  const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  if (!window.isSecureContext) return say("Notifications need the secure (https) address of the portal.");
  if (iphone && !installed) return say("On iPhone, first add the portal to your Home Screen (Share, then “Add to Home Screen”), open it from there, and come back to this page. Needs iOS 16.4 or newer.");
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window))
    return say("This browser cannot show notifications from websites.");

  const blocked = "Notifications are blocked for this site. Allow them in your browser's site settings, then reload.";
  let worker;
  navigator.serviceWorker.ready.then(async registration => {
    worker = registration;
    if (Notification.permission === "denied") return say(blocked);
    const sub = await worker.pushManager.getSubscription();
    show(card.dataset.on === "1" && !!sub && sameKey(sub) && Notification.permission === "granted");
  }).catch(() => say("Notifications could not start. Reload the page."));

  const busy = async (button, work) => {
    button.disabled = true;
    try { await work(); } catch (e) { say(e.message); }
    button.disabled = false;
  };
  on.addEventListener("click", () => busy(on, async () => {
    if (await Notification.requestPermission() !== "granted") return say(blocked);
    say("Turning on…");
    let sub = await worker.pushManager.getSubscription();
    if (sub && !sameKey(sub)) { await sub.unsubscribe(); sub = null; }
    try {
      sub = sub || await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    } catch (e) {
      throw new Error("The browser could not reach its notification service. Check the internet connection and try again.");
    }
    await post("/push/subscribe", { endpoint: sub.endpoint });
    show(true);
  }));
  off.addEventListener("click", () => busy(off, async () => {
    await post("/push/unsubscribe", {});
    const sub = await worker.pushManager.getSubscription();
    if (sub) await sub.unsubscribe();
    show(false);
  }));
  test.addEventListener("click", () => busy(test, async () => {
    say("Sending…");
    say((await post("/push/test", {})).message);
  }));
})();
