
(function () {
  const busy = document.getElementById("busy");
  const busyText = document.getElementById("busy-text");
  const bar = document.getElementById("progress");

  const idleBox = document.getElementById("idle");
  if (idleBox) {
    const life = Number(idleBox.dataset.life) * 1000, warnAt = Math.max(life - 4 * 60 * 1000, life / 2);
    let timer = 0;
    const arm = () => { clearTimeout(timer); idleBox.hidden = true; timer = setTimeout(() => { idleBox.hidden = false; }, warnAt); };
    document.getElementById("stay").addEventListener("click", () => {
      fetch("/keepalive", { credentials: "same-origin", cache: "no-store" }).then(arm, arm);
    });
    window.addEventListener("pageshow", arm);
    arm();
  }

  let slow = 0;
  function idle() { clearTimeout(slow); busy.hidden = true; bar.classList.remove("go"); }
  window.addEventListener("pageshow", idle);

  document.addEventListener("submit", event => {
    const form = event.target;
    if (form.method !== "post") { bar.classList.add("go"); return; }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { event.preventDefault(); return; }
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = "1";
    setTimeout(() => delete form.dataset.sent, 8000);
    if (form.hasAttribute("data-download")) { setTimeout(() => delete form.dataset.sent, 2500); return; }
    if (form.hasAttribute("data-quiet")) { bar.classList.add("go"); return; }
    clearTimeout(slow);
    busyText.textContent = form.dataset.loading || "Working…";
    busy.hidden = false;
    bar.classList.add("go");
  });

  document.addEventListener("click", event => {
    const reveal = event.target.closest("[data-reveal]");
    if (reveal) {
      const input = document.getElementById(reveal.dataset.reveal);
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      reveal.textContent = show ? "Hide" : "Show";
      reveal.setAttribute("aria-pressed", String(show));
      return;
    }
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
        event.shiftKey || link.target || link.hasAttribute("data-download") ||
        link.origin !== location.origin || link.getAttribute("href").startsWith("#")) return;
    const tabs = link.closest("header nav");
    if (tabs) {
      tabs.querySelectorAll("a.on").forEach(a => { a.classList.remove("on"); a.removeAttribute("aria-current"); });
      link.classList.add("on");
      link.setAttribute("aria-current", "page");
    }
  });

  const lock = document.querySelector("[data-countdown]");
  if (lock) {
    const end = Date.now() + Number(lock.dataset.countdown) * 1000;
    const tick = () => {
      const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
      lock.querySelector("b").textContent = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
      if (left) return setTimeout(tick, 500);
      lock.hidden = true;
      lock.parentElement.querySelector("form button.big").disabled = false;
    };
    tick();
  }

  const svg = path => {
    const ns = "http://www.w3.org/2000/svg";
    const icon = document.createElementNS(ns, "svg");
    icon.setAttribute("viewBox", "0 0 24 24"); icon.setAttribute("class", "icon"); icon.setAttribute("aria-hidden", "true");
    icon.appendChild(document.createElementNS(ns, "path")).setAttribute("d", path);
    return icon;
  };
  const touch = window.matchMedia("(pointer: coarse)").matches;
  document.querySelectorAll("input[type=file]").forEach(input => {
    const zone = document.createElement("span");
    zone.className = "drop";
    input.before(zone);
    const picture = zone.appendChild(document.createElement("span"));
    picture.className = "drop-icon";
    picture.appendChild(svg("M12 16V4M7 9l5-5 5 5M5 16v3a1 1 0 001 1h12a1 1 0 001-1v-3"));
    const title = zone.appendChild(document.createElement("strong"));
    const hint = zone.appendChild(document.createElement("span"));
    zone.appendChild(input);
    const camera = touch && input.hasAttribute("capture");
    const empty = () => {
      title.textContent = camera ? "Take a photo" : "Choose a file";
      hint.textContent = touch ? "Tap here" : "or drag and drop it here";
    };
    empty();
    input.addEventListener("change", async () => {
      zone.querySelectorAll("canvas").forEach(c => c.remove());
      const file = input.files[0];
      zone.classList.toggle("chosen", !!file);
      picture.hidden = false;
      if (!file) return empty();
      title.textContent = file.name;
      hint.textContent = (file.size / 1048576 < 0.1 ? "Under 0.1" : (file.size / 1048576).toFixed(1)) + " MB. " +
        (touch ? "Tap to change." : "Click to change.");
      if (!file.type.startsWith("image/") || !window.createImageBitmap) return;
      try {
        const bitmap = await createImageBitmap(file);
        if (input.files[0] !== file) return;
        const scale = Math.min(1, 220 / bitmap.width, 150 / bitmap.height);
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(bitmap.width * scale); canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        picture.hidden = true;
        zone.prepend(canvas);
      } catch (e) {  }
    });
    ["dragenter", "dragover"].forEach(type => input.addEventListener(type, () => zone.classList.add("over")));
    ["dragleave", "drop"].forEach(type => input.addEventListener(type, () => zone.classList.remove("over")));
  });

  const composer = document.querySelector(".composer");
  if (composer && !touch) {
    const box = composer.querySelector("textarea");
    box.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      if (box.value.trim()) composer.requestSubmit();
    });
    const keys = document.createElement("p");
    keys.className = "keys";
    keys.textContent = "Enter sends. Shift+Enter starts a new line.";
    composer.after(keys);
  }

  const menu = document.querySelector("details.more");
  if (menu) {
    document.addEventListener("click", event => { if (!menu.contains(event.target)) menu.open = false; });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && menu.open) { menu.open = false; menu.querySelector("summary").focus(); }
    });
  }

  const mark = n => {
    document.title = (n ? "(" + n + ") " : "") + document.title.replace(/^\(\d+\) /, "");
    if (navigator.setAppBadge) (n ? navigator.setAppBadge(n) : navigator.clearAppBadge()).catch(() => {});
  };

  const bell = document.querySelector("[data-count-url]");
  if (bell) {
    const badges = document.querySelectorAll(".bell .count, .menu-button .count");
    let last = Number(badges[0].textContent) || 0;
    mark(last);
    setInterval(async () => {
      try {

        const resp = await fetch(bell.dataset.countUrl, { cache: "no-store" });
        if (!resp.ok || resp.redirected) return;
        const { unread, waiting } = await resp.json();
        const show = (b, n) => {
          const up = n > (Number(b.textContent) || 0);
          b.textContent = n; b.hidden = !n;
          if (up) { b.classList.remove("bump"); void b.offsetWidth; b.classList.add("bump"); }
        };
        badges.forEach(b => show(b, unread));
        document.querySelectorAll("[data-waiting]").forEach(b => show(b, waiting[b.dataset.waiting] || 0));
        if (unread > last) document.getElementById("toast").hidden = false;
        last = unread;
        mark(unread);
      } catch (e) {  }
    }, 20000);
  } else if (navigator.clearAppBadge) {
    navigator.clearAppBadge().catch(() => {});
  }

  const chat = document.querySelector("[data-chat]");
  if (chat) {
    const list = chat.querySelector(".messages");
    const typing = chat.querySelector(".typing");
    const box = chat.querySelector("textarea");
    const draft = "draft:" + chat.dataset.chat;
    let last = Number(chat.dataset.last), pending = chat.dataset.pending === "1";
    const bottom = () => { list.scrollTop = list.scrollHeight; };
    const add = m => {
      const item = document.createElement("div");
      item.className = "msg new " + m.sender + (m.mine ? " mine" : "");
      if (m.who) item.appendChild(document.createElement("small")).textContent = m.who + " · " + m.time;
      item.appendChild(document.createElement("p")).textContent = m.body;
      if (m.source) {
        const link = item.appendChild(document.createElement("a"));
        link.href = m.source; link.target = "_blank"; link.rel = "noopener noreferrer";
        link.textContent = "Source: " + (m.source.includes("who.int") ? "WHO" : "NHS (UK)");
      }
      list.appendChild(item);
    };
    try {
      if (box && sessionStorage.getItem(draft)) { box.value = sessionStorage.getItem(draft); }
      sessionStorage.removeItem(draft);
    } catch (e) {  }
    bottom();

    const composer = chat.querySelector(".composer");
    if (composer && window.matchMedia("(max-width: 960px)").matches) composer.scrollIntoView({ block: "nearest" });
    const check = async () => {
      if (document.hidden) return setTimeout(check, 4000);
      try {
        const resp = await fetch(chat.dataset.chat + "?after=" + last, { cache: "no-store" });
        if (resp.redirected) return location.reload();
        if (resp.ok) {
          const data = await resp.json();
          if (data.status !== chat.dataset.status) {
            try { if (box) sessionStorage.setItem(draft, box.value); } catch (e) {  }
            return location.reload();
          }
          data.messages.forEach(m => { add(m); last = m.id; });
          pending = data.pending;
          typing.hidden = !pending;
          if (data.messages.length) bottom();
        }
      } catch (e) {  }
      setTimeout(check, pending ? 1500 : 4000);
    };
    setTimeout(check, 1500);
  }

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  const install = document.querySelector(".install");
  if (install) {
    const button = install.querySelector("button");
    const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
    let offer = null;
    window.addEventListener("beforeinstallprompt", e => {
      e.preventDefault();
      offer = e;
      install.hidden = button.hidden = false;
    });
    window.addEventListener("appinstalled", () => { install.hidden = true; });
    button.addEventListener("click", async () => {
      if (!offer) return;
      offer.prompt();
      await offer.userChoice;
      offer = null;
      button.hidden = true;
    });

    if (!installed && /iphone|ipad|ipod/i.test(navigator.userAgent)) {
      install.hidden = false;
      install.querySelector("[data-ios]").hidden = false;
    }
  }

  const reading = document.querySelector("[data-poll]");
  if (reading) {
    const check = async () => {
      try {
        const resp = await fetch(reading.dataset.poll, { cache: "no-store" });
        if (resp.redirected) return location.reload();
        if (resp.ok && (await resp.json()).state !== "running") return location.reload();
      } catch (e) {  }
      setTimeout(check, 3000);
    };
    setTimeout(check, 2000);
  }

  if (window.IntersectionObserver && matchMedia("(prefers-reduced-motion: no-preference)").matches) {
    [[".band.services", "ul", 0.2], [".band.steps", "ol", 0.35]].forEach(([band, list, ratio]) => {
      const section = document.querySelector(band);
      if (!section) return;
      section.classList.add("wait");
      new IntersectionObserver(([seen]) => {
        if (!seen.isIntersecting) section.classList.remove("play");
        else if (seen.intersectionRatio >= ratio) section.classList.add("play");
      }, { threshold: [0, ratio] }).observe(section.querySelector(list));
    });
  }
})();

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-print]");
  if (button) { event.preventDefault(); window.print(); }
});

(function () {
  const layer = document.querySelector("[data-popup]");
  if (!layer) return;
  const card = layer.querySelector(".popup");
  const ok = layer.querySelector("[data-popup-close]");
  const before = document.activeElement;
  let timer = 0;
  const close = () => {
    clearTimeout(timer);
    layer.hidden = true;
    document.removeEventListener("keydown", keys);
    if (before && before.focus && document.contains(before)) { try { before.focus({ preventScroll: true }); } catch (e) {} }
  };
  const keys = (event) => {
    if (event.key === "Escape" || event.key === "Enter") { event.preventDefault(); close(); }
    if (event.key === "Tab") { event.preventDefault(); ok.focus(); }
  };
  layer.hidden = false;
  ok.focus({ preventScroll: true });
  document.addEventListener("keydown", keys);
  ok.addEventListener("click", close);
  layer.addEventListener("click", (event) => { if (!card.contains(event.target)) close(); });
  if (layer.dataset.tone !== "bad") timer = setTimeout(close, 9000);
})();
(function () {
  const toast = document.getElementById("toast");
  if (!toast) return;
  let timer = 0;
  new MutationObserver(() => {
    clearTimeout(timer);
    if (!toast.hidden) timer = setTimeout(() => { toast.hidden = true; }, 8000);
  }).observe(toast, { attributes: true, attributeFilter: ["hidden"] });
})();

document.addEventListener("click", event => {
  const link = event.target.closest && event.target.closest("a.press");
  if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  event.preventDefault();
  link.classList.remove("pressing");
  void link.offsetWidth;
  link.classList.add("pressing");
  setTimeout(() => { window.location.href = link.href; }, 230);
});

document.addEventListener("submit", event => {
  const form = event.target;
  if (!form.classList || !form.classList.contains("cookie") || !window.fetch) return;
  event.preventDefault();
  fetch(form.action + "?next=/", { credentials: "same-origin" }).then(() => form.remove(), () => form.submit());
});
