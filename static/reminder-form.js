(() => {
  const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MEALS = { before: ", before meals", after: ", after meals", with: ", with food" };
  const label = (hhmm) => {
    const h = parseInt(hhmm.slice(0, 2), 10);
    return `${h % 12 || 12}:${hhmm.slice(3, 5)} ${h >= 12 ? "PM" : "AM"}`;
  };
  const words = (parts) => parts.length <= 2 ? parts.join(" and ") : parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1];
  const dayText = (value) => {
    const d = new Date(value + "T00:00:00");
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  };

  const setup = (box) => {
    const p = box.dataset.prefix || "";
    const field = (name) => box.querySelector(`[name="${p}${name}"]`);
    const rows = box.querySelector("[data-times]");
    const every = box.querySelector("[data-everyday]");
    const week = box.querySelector("[data-weekdays]");
    const out = box.querySelector("[data-summary]");

    const times = () => [...rows.querySelectorAll('input[type=time]')].map(i => i.value).filter(Boolean)
      .filter((v, i, all) => all.indexOf(v) === i).sort();

    const summary = () => {
      const amount = field("amount").value.trim();
      const name = [field("medicine").value.trim(), field("dosage").value.trim()].filter(Boolean).join(" ");
      const what = amount && name ? `${amount} of ${name}` : (amount || name || "your medicine");
      const t = times();
      const when = t.length ? words(t.map(label)) : "the times you choose";
      let every_ = "every day";
      if (!every.checked) {
        const picked = [...week.querySelectorAll("input:checked")].map(i => WEEK[+i.value]);
        every_ = picked.length ? "on " + words(picked) : "on the days you choose";
      }
      const meal = box.querySelector(`input[name="${p}meal"]:checked`);
      let text = `Take ${what} at ${when}, ${every_}${meal ? (MEALS[meal.value] || "") : ""}.`;
      const end = field("end_date").value;
      if (end) { const e = dayText(end); if (e) text += ` Until ${e}.`; }
      out.textContent = text;
    };

    const syncRemove = () => {
      const all = rows.querySelectorAll(".timerow");
      all.forEach(r => { r.querySelector("[data-remove-time]").hidden = all.length < 2; });
    };

    const addRow = (value) => {
      const row = document.createElement("div");
      row.className = "timerow";
      const input = document.createElement("input");
      input.type = "time"; input.name = p + "time"; input.value = value; input.required = true;
      input.setAttribute("aria-label", "Time " + (rows.children.length + 1));
      const remove = document.createElement("button");
      remove.type = "button"; remove.className = "secondary small"; remove.textContent = "Remove";
      remove.setAttribute("data-remove-time", "");
      row.append(input, remove);
      rows.append(row);
      syncRemove();
      return input;
    };

    const setTimes = (list) => {
      rows.textContent = "";
      list.forEach(addRow);
    };

    box.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button || !box.contains(button)) return;
      if (button.hasAttribute("data-add-time")) {
        const last = times().pop() || "08:00";
        const hour = (parseInt(last.slice(0, 2), 10) + 4) % 24;
        addRow(String(hour).padStart(2, "0") + last.slice(2)).focus();
        summary();
      } else if (button.hasAttribute("data-remove-time")) {
        button.closest(".timerow").remove();
        syncRemove(); summary();
      } else if (button.dataset.preset) {
        setTimes(button.dataset.preset.split(","));
        summary();
      }
    });

    every.addEventListener("change", () => { week.hidden = every.checked; summary(); });
    box.addEventListener("input", summary);
    box.addEventListener("change", summary);
    syncRemove();
    summary();
  };

  document.querySelectorAll("[data-remfields]").forEach(setup);

  document.querySelectorAll("[data-use]").forEach((box) => {
    const body = box.closest("fieldset").querySelector("[data-itembody]");
    const apply = () => {
      body.classList.toggle("off", !box.checked);
      body.querySelectorAll("input, button, select").forEach(el => { el.disabled = !box.checked; });
    };
    box.addEventListener("change", apply);
    apply();
  });
})();
