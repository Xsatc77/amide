// Calendar: switch views from the dropdown, and show what's due when a line, block or card is clicked.
(() => {
  // Ignore on a body-photo reminder saves as soon as it is ticked.
  document.querySelectorAll("input[type=checkbox][data-autosubmit]").forEach((box) => box.addEventListener("change", () => box.form.submit()));
  const select = document.getElementById("cal-view");
  select.addEventListener("change", () => select.form.submit());

  const data = JSON.parse(document.getElementById("cal-data").textContent).occurrences;
  const dialog = document.getElementById("cal-dialog");
  const $ = (id) => document.getElementById(id);

  function show(key) {
    const occ = data[key];
    if (!occ) return;
    $("cal-dialog-title").textContent = occ.name;
    $("cal-dialog-date").textContent = occ.date;
    $("cal-dialog-edit").href = occ.edit_url;
    dialog.className = `dialog cal-dialog cal-status-${occ.status}`;
    $("cal-dialog-items").replaceChildren(...occ.items.map((i) => {
      const li = document.createElement("li");
      const head = document.createElement("strong");
      head.textContent = i.peptide;
      const dose = document.createElement("span");
      dose.className = "cal-due-dose";
      dose.textContent = i.dose + (i.step ? ` · titration step ${i.step}` : "");
      const meta = document.createElement("span");
      meta.className = "small muted";
      meta.textContent = [i.time, i.route, i.inventory && `Inventory: ${i.inventory}`].filter(Boolean).join(" · ");
      li.append(head, dose, meta);
      if (occ.today && !i.logged) {            // due today and not logged yet: straight to the Today page's site picker and Log button
        const log = document.createElement("a");
        log.className = "btn btn-primary cal-log-link";
        log.href = `/today#dose-${i.item_id}`;
        log.textContent = "Pick site & log dose";
        li.append(log);
      }
      return li;
    }));
    dialog.showModal();
  }

  // Close-on-backdrop only fires when BOTH the press and release land on the backdrop itself -- a
  // `click` event's target is the dialog element whenever the mouseup lands on the backdrop, even
  // if the mousedown that started a text-selection drag (e.g. copying a peptide name) began inside
  // the dialog's content.
  let mousedownOnBackdrop = false;
  document.addEventListener("mousedown", (e) => { mousedownOnBackdrop = e.target === dialog; });
  // The workout icon names the day's workout. It sits inside the week view's link to the day, so it stops that link.
  const workoutDialog = $("cal-workout-dialog");
  function showWorkout(icon) {
    $("cal-workout-name").textContent = icon.dataset.workout;
    $("cal-workout-date").textContent = icon.dataset.date;
    workoutDialog.showModal();
  }
  document.addEventListener("keydown", (e) => {
    const icon = e.target.closest && e.target.closest("[data-workout]");
    if (icon && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); showWorkout(icon); }
  });
  document.addEventListener("click", (e) => {
    const icon = e.target.closest("[data-workout]");
    if (icon) { e.preventDefault(); e.stopPropagation(); showWorkout(icon); return; }
    if (e.target.closest("[data-close-workout]") || e.target === workoutDialog) { workoutDialog.close(); return; }
    const el = e.target.closest("[data-key]");
    if (el) show(el.dataset.key);
    if (e.target.closest("[data-close]") || (mousedownOnBackdrop && e.target === dialog)) dialog.close();
  });
})();
