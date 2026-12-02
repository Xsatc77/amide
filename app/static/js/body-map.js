// Journal body map: where each ticked side effect is felt.
//  - "Mark on Body" (beside a ticked side effect) opens the editor popup; Done writes one hidden input per marked area into the entry form
//    (name="areas", value "<area key>@<side effect name>"), which the server saves.
//  - "View on Body" (in the entries list) opens the read-only popup shaded from the entry's marks.
(() => {
  const form = document.querySelector("#journal-dialog form");
  const editor = document.getElementById("effect-body-dialog");
  const viewer = document.getElementById("effect-view-dialog");
  if (!form || !editor) return;

  const effectInputs = (effect) => [...form.querySelectorAll('input[type="hidden"][name="areas"]')].filter((i) => i.value.slice(i.value.indexOf("@") + 1) === effect);
  const keysOf = (effect) => effectInputs(effect).map((i) => i.value.slice(0, i.value.indexOf("@")));
  const areaEls = (root) => [...root.querySelectorAll("[data-area]")];
  const setSelected = (el, on) => {
    el.classList.toggle("selected", on);
    el.setAttribute("aria-pressed", on ? "true" : "false");
  };

  // Each side effect's tick box and its Mark on Body button: shown only while ticked, with the number of areas marked.
  function chipFor(button) {
    return button.closest(".effect-chip");
  }
  function box(button) {
    return chipFor(button).querySelector('input[type="checkbox"]');
  }
  function refresh(button) {
    const ticked = box(button).checked;
    const n = keysOf(button.dataset.effect).length;
    button.hidden = !ticked;
    button.textContent = n ? `Mark on Body (${n})` : "Mark on Body";
  }
  const buttons = () => [...form.querySelectorAll('[data-action="mark-effect-body"]')];
  buttons().forEach(refresh);
  form.addEventListener("change", (e) => {
    const b = e.target.closest(".effect-chip") && e.target.closest(".effect-chip").querySelector('[data-action="mark-effect-body"]');
    if (!b || e.target.type !== "checkbox") return;
    if (!e.target.checked) effectInputs(b.dataset.effect).forEach((i) => i.remove());      // unticked: its marks go too (the server drops them as well)
    refresh(b);
  });

  let current = null;
  function openEditor(button) {
    current = button;
    editor.querySelector("[data-effect-name]").textContent = button.dataset.effect;
    const keys = new Set(keysOf(button.dataset.effect));
    areaEls(editor).forEach((el) => setSelected(el, keys.has(el.dataset.area)));
    editor.showModal();
  }
  function toggle(el) {
    setSelected(el, !el.classList.contains("selected"));
  }
  editor.addEventListener("click", (e) => {
    const el = e.target.closest("[data-area]");
    if (el) toggle(el);
  });
  editor.addEventListener("keydown", (e) => {
    const el = e.target.closest && e.target.closest(".body-area");
    if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); toggle(el); }
  });

  function done() {
    if (!current) return;
    const effect = current.dataset.effect;
    effectInputs(effect).forEach((i) => i.remove());
    const host = form.querySelector("fieldset.form-section");
    areaEls(editor).filter((el) => el.classList.contains("selected")).forEach((el) => {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "areas";
      input.value = `${el.dataset.area}@${effect}`;
      host.prepend(input);
    });
    refresh(current);
    editor.close();
  }

  function openViewer(button) {
    viewer.querySelector("[data-effect-name]").textContent = button.dataset.effect;
    const keys = new Set((button.dataset.areas || "").split(" ").filter(Boolean));
    areaEls(viewer).forEach((el) => el.classList.toggle("selected", keys.has(el.dataset.area)));
    viewer.showModal();
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    switch (btn.dataset.action) {
      case "mark-effect-body": openEditor(btn); break;
      case "body-done": done(); break;
      case "body-cancel": if (editor.contains(btn)) editor.close(); break;
      case "body-clear": areaEls(editor).forEach((el) => setSelected(el, false)); break;
      case "view-effect-body": if (viewer) openViewer(btn); break;
      case "body-view-close": if (viewer) viewer.close(); break;
    }
  });
  [editor, viewer].filter(Boolean).forEach((dlg) => {
    let downOnBackdrop = false;
    dlg.addEventListener("mousedown", (e) => { downOnBackdrop = e.target === dlg; });
    dlg.addEventListener("click", (e) => { if (downOnBackdrop && e.target === dlg) dlg.close(); });
  });
})();
