// Helpers shared by the Check page (app.js) and the Execute page (execute.js).
// All model and protocol text goes through textContent.

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

const fmt = (n) => (Number.isInteger(n) ? String(n) : String(+Number(n).toFixed(2)));

function channels(list = []) {
  if (!list.length) return "–";
  const contiguous = list.every((c, i) => i === 0 || c === list[i - 1] + 1);
  return contiguous && list.length > 1 ? `${list[0]}–${list[list.length - 1]}` : list.join(", ");
}

function describeStep(s) {
  if (s.action === "incubate" || s.action === "shake") {
    const parts = [s.action, s.labware, `${fmt(s.duration_s)} s`];
    if (s.speed_rpm != null) parts.push(`${fmt(s.speed_rpm)} rpm`);
    parts.push(s.temperature_c != null ? `${fmt(s.temperature_c)} °C` : "room temperature");
    return parts.join(" · ");
  }
  const parts = [s.action];
  if (s.volume_ul) parts.push(`${fmt(s.volume_ul)} µL`);
  parts.push(s.labware);
  if (s.column != null) parts.push(`column ${s.column}`);
  parts.push(`channel${(s.channels || []).length === 1 ? "" : "s"} ${channels(s.channels)}`);
  return parts.join(" · ");
}

function volumes(obj = {}) {
  const entries = Object.entries(obj);
  return entries.length ? entries.map(([k, v]) => `${k}: ${fmt(v)} µL`).join(", ") : "none listed";
}

// Knowledge-base template text with {placeholders} highlighted; {{ and }} are literal braces.
function template(text) {
  const span = el("span", {});
  for (const part of String(text).split(/(\{\{|\}\}|\{[^{}]+\})/)) {
    if (part === "{{") span.append("{");
    else if (part === "}}") span.append("}");
    else if (/^\{[^{}]+\}$/.test(part)) span.append(el("code", { class: "ph", text: part.slice(1, -1).split(":")[0] }));
    else if (part) span.append(part);
  }
  return span;
}

const PROPOSAL_KINDS = {
  add_fix: (p) => `Add a fix to ${p.target}`,
  replace_fixes: (p) => `Replace the fixes of ${p.target}`,
  new_entry: (p) => `New entry ${p.proposed.code || ""}`,
};

// A knowledge-base proposal. With `review`, pending proposals get Approve / Reject buttons that
// POST to the server and then call review(pid, result).
function proposalView(p, review) {
  const proposed = p.proposed || {};
  const status = p.status || (p.problems && p.problems.length ? "not kept" : "pending");
  const statusKind = { approved: "ok", rejected: "bad", pending: "running", "not kept": "bad" }[status] || "";
  const box = el("div", { class: "proposal" },
    el("div", { class: "proposal-head" },
      el("strong", { text: (PROPOSAL_KINDS[p.kind] || ((x) => x.kind))(p) }),
      el("span", { class: `chip ${statusKind}`, text: status }),
      p.id ? el("span", { class: "muted mono", text: p.id }) : null));
  const dl = el("dl", { class: "kv" });
  if (p.kind === "new_entry") {
    dl.append(el("dt", { text: "Title" }), el("dd", { text: proposed.title || "–" }),
      el("dt", { text: "Explanation" }), el("dd", {}, template(proposed.explanation || "–")),
      el("dt", { text: "Applies when" }), el("dd", { class: "mono", text: JSON.stringify(proposed.when || {}) }));
  }
  dl.append(el("dt", { text: "Fix" }), el("dd", {}, template(proposed.fix || "")),
    el("dt", { text: "Why" }), el("dd", { text: proposed.why || "–" }));
  if (proposed.fix_example && proposed.fix_example !== proposed.fix) {
    dl.append(el("dt", { text: "Filled in for this run" }), el("dd", { text: proposed.fix_example }));
  }
  if (proposed.fix_as_written && proposed.fix_as_written !== proposed.fix) {
    dl.append(el("dt", { text: "As written" }), el("dd", { class: "muted", text: proposed.fix_as_written }));
  }
  const ev = p.evidence || {};
  if (ev.round != null) {
    dl.append(el("dt", { text: "Evidence" }), el("dd", {
      text: `${p.protocol ? p.protocol + ", " : ""}round ${ev.round}, step ${ev.step}: the failure had repeated ${ev.repeats} time(s); `
        + `${(ev.edits_applied || []).length} edit(s) applied${p.problems && p.problems.length ? "" : " and the protocol then passed every stage"}.`,
    }));
  }
  if (p.warnings && p.warnings.length) {
    dl.append(el("dt", { text: "Check before approving" }), el("dd", {}, el("ul", { class: "spec-list" }, ...p.warnings.map((w) => el("li", { text: w })))));
  }
  if (p.problems && p.problems.length) dl.append(el("dt", { text: "Not kept" }), el("dd", { text: p.problems.join("; ") }));
  if (p.reviewed) dl.append(el("dt", { text: "Reviewed" }), el("dd", { text: `${p.reviewed.date}${p.reviewed.comment ? ": " + p.reviewed.comment : ""}` }));
  box.append(dl);

  if (review && status === "pending" && p.id) {
    const note = el("span", { class: "hint" });
    const act = async (decision, button) => {
      for (const b of box.querySelectorAll("button")) b.disabled = true;
      note.textContent = decision === "approve" ? "Adding it to the knowledge base…" : "Rejecting…";
      try {
        const res = await fetch(`/api/proposals/${encodeURIComponent(p.id)}/${decision}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const body = await res.json();
        if (!res.ok) throw new Error(body.error || res.statusText);
        note.textContent = decision === "approve" ? `Approved: ${body.entry.id} updated. Future runs will see it.` : "Rejected. It stays on record.";
        review(p.id, body);
      } catch (err) {
        note.textContent = `Could not ${decision}: ${err.message}`;
        for (const b of box.querySelectorAll("button")) b.disabled = false;
      }
    };
    const approve = el("button", { type: "button", class: "primary", text: "Approve and add to knowledge base" });
    const reject = el("button", { type: "button", text: "Reject" });
    approve.addEventListener("click", () => act("approve", approve));
    reject.addEventListener("click", () => act("reject", reject));
    box.append(el("div", { class: "actions" }, approve, reject, note));
  }
  return box;
}

function renderEdit(edit) {
  if (edit.op === "set_initial_volume") {
    return el("li", { text: `Load ${fmt(edit.volume_ul)} µL into ${edit.labware} before the run` });
  }
  if (edit.op === "replace_step") {
    const steps = edit.new_steps || [];
    const head = steps.length ? `Replace step ${edit.step} with ${steps.length} step(s):` : `Delete step ${edit.step}`;
    return el("li", {}, el("span", { text: head }),
      steps.length ? el("ul", {}, ...steps.map((s) => el("li", { class: "mono", text: describeStep(s) }))) : null);
  }
  return el("li", { class: "mono", text: JSON.stringify(edit) });
}

// ---------- hover explanations ----------
// Any element with data-tip shows its text in one floating box on hover or keyboard focus. Explanations live
// here so labels and buttons can stay short.
(function () {
  let box = null;
  const hide = () => { if (box) box.hidden = true; };
  const show = (target) => {
    if (!box) {
      box = el("div", { id: "tip", role: "tooltip" });
      document.body.append(box);
    }
    box.textContent = target.getAttribute("data-tip");
    box.hidden = false;
    const r = target.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left + r.width / 2 - b.width / 2, window.innerWidth - b.width - 8));
    const below = r.bottom + 8;
    box.style.left = `${left}px`;
    box.style.top = `${below + b.height > window.innerHeight - 8 ? Math.max(8, r.top - b.height - 8) : below}px`;
  };
  const tipped = (e) => (e.target instanceof Element ? e.target.closest("[data-tip]") : null);
  document.addEventListener("mouseover", (e) => { const t = tipped(e); if (t) show(t); else hide(); });
  document.addEventListener("focusin", (e) => { const t = tipped(e); if (t) show(t); else hide(); });
  document.addEventListener("focusout", hide);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
  window.addEventListener("scroll", hide, true);
})();

// A small "i" that explains what sits next to it.
function info(text) {
  return el("button", { type: "button", class: "info", "data-tip": text, "aria-label": text, text: "i" });
}

function table(headers, rows) {
  return el("table", { class: "tbl" },
    el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((cells) => el("tr", {}, ...cells.map((c) =>
      (c instanceof Node ? el("td", {}, c) : el("td", { class: typeof c === "number" ? "num" : "", text: typeof c === "number" ? fmt(c) : String(c ?? "–") })))))));
}

// What each target is called on the page: PreCheck alone (PyLabRobot's labware and devices), AHC mode (only what
// AHC accepts), or the lab's own VENUS labware on its STARlet.
const TARGET_LABELS = { plr: "PreCheck alone", ahc: "AHC mode", lab: "Lab labware" };
function targetLabel(target) { return TARGET_LABELS[target] || TARGET_LABELS.lab; }
