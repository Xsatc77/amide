// Today view: injection-site picker dialog.
(() => {
  const dialog = document.getElementById("site-dialog");
  if (!dialog) return;  // No due items need a site today
  const siteDataEl = document.getElementById("site-data");
  const siteData = siteDataEl ? JSON.parse(siteDataEl.textContent) : {};
  let activeForm = null;

  function paintDots(itemId) {
    const data = siteData[itemId];
    dialog.querySelectorAll("circle[data-site]").forEach((circle) => {
      const site = circle.dataset.site;
      circle.classList.remove("site-dot-last", "site-dot-recommended", "site-dot-available", "site-dot-ineligible");
      if (!data || !data.sites.some((s) => s.value === site)) {
        circle.classList.add("site-dot-ineligible");
      } else if (data.last === site) {
        circle.classList.add("site-dot-last");
      } else if (data.recommended === site) {
        circle.classList.add("site-dot-recommended");
      } else {
        circle.classList.add("site-dot-available");
      }
    });
  }

  // The dose due now, the last one actually injected, and a way into the calculator, for the item whose picker is open
  const syringeSelect = dialog.querySelector("[data-site-syringe]");
  const perMl = () => Number(syringeSelect.selectedOptions[0]?.dataset.perMl) || 100;
  const unitsText = (ml) => `${Number((ml * perMl()).toFixed(1))} units in U-${Number(perMl().toFixed(2))}`;
  let activeItem = null;

  // What the current and the last dose come to on the syringe that is picked (the same mL is more or fewer units on another syringe)
  function showUnits() {
    const data = siteData[activeItem] || {};
    dialog.querySelector("[data-site-dose-units]").textContent = data.dose_ml ? `= ${unitsText(data.dose_ml)}` : "";
    dialog.querySelector("[data-site-last-units]").textContent = data.last_ml ? `= ${unitsText(data.last_ml)}` : "";
    const unitsInput = dialog.querySelector("[data-site-units]");
    if (data.on_syringe && data.dose_ml) unitsInput.value = Number((data.dose_ml * perMl()).toFixed(1));
    const capacity = Number(syringeSelect.selectedOptions[0]?.dataset.capacity) || 0;
    const warn = dialog.querySelector("[data-site-warn]");
    warn.hidden = !(capacity && data.dose_ml && data.dose_ml > capacity + 1e-9);
    warn.textContent = warn.hidden ? "" : `This draw (${Number(data.dose_ml.toFixed(3))} mL) is more than this ${capacity} mL syringe holds.`;
  }
  // The open vial may hold less than the draw: say so (and where the rest comes from), or offer a new vial to open first.
  function showVialShort() {
    const data = siteData[activeItem] || {};
    const box = dialog.querySelector("[data-site-vial]");
    const typed = Number(dialog.querySelector("[data-site-units]").value);
    const needMl = data.on_syringe ? typed / perMl() : data.dose_ml;
    const leftMl = data.vial_left_ml;
    box.hidden = !(leftMl != null && needMl && needMl > leftMl + 1e-6);
    if (box.hidden) return;
    const show = (ml) => data.on_syringe ? `${Number((ml * perMl()).toFixed(1))} units` : `${Number(ml.toFixed(3))} mL`;
    dialog.querySelector("[data-site-vial-text]").textContent = data.vial_next
      ? `This vial has ${show(leftMl)}; the other ${show(needMl - leftMl)} will be drawn from your next open vial.`
      : `This vial has only ${show(leftMl)} left and this draw is ${show(needMl)}.`;
    const calc = dialog.querySelector("[data-site-vial-calc]");
    calc.hidden = !!data.vial_next;
    calc.href = data.calc_url || "/calculator";
  }
  syringeSelect.addEventListener("change", () => { showUnits(); showVialShort(); });
  dialog.querySelector("[data-site-units]").addEventListener("input", showVialShort);

  // The dose due now, the last one actually injected, and a way into the calculator, for the item whose picker is open
  function fillInfo(itemId) {
    const data = siteData[itemId] || {};
    activeItem = itemId;
    dialog.querySelector("[data-site-dose]").textContent = data.dose || "Not set";
    dialog.querySelector("[data-site-last]").textContent = data.last_dose || "Never logged";
    dialog.querySelector("[data-site-calc]").href = data.calc_url || "/calculator";
    dialog.querySelector("[data-site-units]").value = data.dose_amount || "";                       // starts at the protocol's dose; change it to what is really injected
    dialog.querySelector("[data-site-units-label]").textContent = data.dose_unit || "";
    dialog.querySelector("[data-site-units-title]").textContent = data.on_syringe ? "How Many Units?" : "Amount";            // units on the syringe only when the strength says how much to draw
    showUnits();
    showVialShort();
  }

  // "Log dose" itself opens the picker for any item that needs a site -- picking one both fills
  // it in AND submits, so there's a single action per row instead of a separate "Pick site" button
  // easy to miss next to it (a real mis-click the owner ran into: hitting "Log dose" logged the
  // item on its bare recommended default instead of opening the picker).
  document.querySelectorAll('[data-action="log-dose"][data-needs-site]').forEach((btn) => btn.addEventListener("click", () => {
    activeForm = btn.closest("form");
    paintDots(btn.dataset.itemId);
    fillInfo(btn.dataset.itemId);
    dialog.showModal();
  }));

  dialog.querySelectorAll('circle[data-site]').forEach((circle) => circle.addEventListener("click", () => {
    if (circle.classList.contains("site-dot-ineligible") || !activeForm) return;
    const input = activeForm.querySelector("[data-site-input]");
    if (input) input.value = circle.dataset.site;
    const dose = activeForm.querySelector("[data-dose-hidden]");
    if (dose) dose.value = dialog.querySelector("[data-site-units]").value;
    const syringeInput = activeForm.querySelector("[data-syringe-input]");
    if (syringeInput) syringeInput.value = syringeSelect.value;                                   // the syringe picked here is the one taken from Inventory
    dialog.close();
    activeForm.submit();
  }));

  dialog.querySelectorAll('[data-action="close-site"]').forEach((btn) => btn.addEventListener("click", () => dialog.close()));
  // Close only when BOTH the press and release land on the backdrop itself -- a `click` event's
  // target is the dialog element whenever the mouseup lands on the backdrop, even if the mousedown
  // that started a text-selection drag began inside the dialog.
  let mousedownOnBackdrop = false;
  dialog.addEventListener("mousedown", (e) => { mousedownOnBackdrop = e.target === dialog; });
  dialog.addEventListener("click", (e) => { if (mousedownOnBackdrop && e.target === dialog) dialog.close(); });
})();

// Today view: dismiss the empty-vial banner (shown after a dose emptied its vial) without
// discarding it -- just drop the query param and hide the banner, same "no reload needed" pattern
// the Inventory page's expiry-prompt flow uses for its own query param.
(() => {
  const banner = document.querySelector("[data-empty-vial-banner]");
  if (!banner) return;
  const dismissBtn = banner.querySelector('[data-action="dismiss-empty-vial"]');
  if (dismissBtn) {
    dismissBtn.addEventListener("click", () => {
      banner.remove();
      if (window.location.search.includes("empty_vial")) {
        window.history.replaceState({}, "", "/today");
      }
    });
  }
})();

// Today view: the Hold button opens that medicine's list of titration doses.
(() => {
  document.querySelectorAll('[data-action="open-hold"]').forEach((btn) => btn.addEventListener("click", () => document.getElementById(btn.dataset.dialog).showModal()));
  document.querySelectorAll('[data-action="close-hold"]').forEach((btn) => btn.addEventListener("click", () => btn.closest("dialog").close()));
})();
