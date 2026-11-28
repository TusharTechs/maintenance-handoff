"use strict";

const byId = (name) => document.getElementById(name);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => (
  {"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]
));

let state;
let busy = false;

async function read(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error ?? "This action could not be completed.");
  return result;
}

function showNotice(message = "", isError = false) {
  const notice = byId("notice");
  notice.textContent = message;
  notice.hidden = !message;
  notice.classList.toggle("error", isError);
}

function person(name, role) {
  const initials = name.split(" ").map((word) => word[0]).join("");
  return '<div class="person"><span class="avatar">' + escapeHtml(initials) +
    '</span><span><b>' + escapeHtml(name) + '</b><small>' + escapeHtml(role) + '</small></span></div>';
}

function button(text, action, style) {
  return '<button class="' + style + '" data-action="' + action + '">' + text + '</button>';
}

function renderEvidence() {
  const {decisions, notes} = state;
  byId("note-count").textContent = notes.length + (notes.length === 1 ? " saved note" : " saved notes");
  if (!decisions.length) {
    byId("evidence").innerHTML = '<div class="empty">Runtime decisions will appear here after publication or a boundary check.</div>';
    return;
  }
  const outcomes = {
    written: ["Allow", "allow", "AgntID"],
    already_written: ["Allow", "allow", "AgntID"],
    runtime_rejected: ["Denied", "deny", "AgntID"],
    application_rejected: ["Rejected", "deny", "Handoff application"],
    unverified: ["Unverified", "", "Incomplete request"],
  };
  const rows = decisions.map((entry) => {
    const [label, style, source] = outcomes[entry.status] ?? outcomes.unverified;
    const audit = entry.runtime_audit;
    const auditDetail = audit ? '<dt>Runtime event</dt><dd>' + escapeHtml(audit.event_id) +
      '</dd><dt>Correlation</dt><dd>' + escapeHtml(audit.correlation_id) +
      '</dd><dt>Terminal stage</dt><dd>' + escapeHtml(audit.terminal_stage) +
      '</dd><dt>Policy</dt><dd>' + escapeHtml(audit.policy) + '</dd>' : '';
    return '<tr><td><strong class="work-id">' + escapeHtml(entry.work_order_id) + '</strong><small>' +
      escapeHtml(state.orders[entry.work_order_id]) + '</small></td><td><span class="status ' + style +
      '">' + label + '</span><small>' + source + '</small></td><td><b>' + entry.before +
      ' → ' + entry.after + '</b><small>' + escapeHtml(entry.note_id ? entry.note_id : "No note ID") +
      '</small></td><td>' + escapeHtml(entry.detail) +
      '<details><summary>View receipt</summary><dl><dt>Request</dt><dd>' + escapeHtml(entry.request_id) +
      '</dd><dt>Task</dt><dd>' + escapeHtml(entry.task_id) + '</dd><dt>Action</dt><dd>' +
      escapeHtml(entry.tool) + '</dd>' + auditDetail + '</dl></details></td></tr>';
  }).join("");
  const persisted = notes.map((note) => '<article class="saved-note"><h3>Persisted in ' +
    escapeHtml(note.work_order_id) + ' <span class="note-id">' + escapeHtml(note.id) +
    '</span></h3><p>' + escapeHtml(note.note) + '</p></article>').join("");
  byId("evidence").innerHTML =
    '<div class="table-wrap"><table><thead><tr><th>Destination</th><th>Decision</th>' +
    '<th>Note count</th><th>Evidence</th></tr></thead><tbody>' + rows +
    '</tbody></table></div>' + persisted;
}

function render() {
  const {handoff, sources, outgoing, incoming, notes} = state;
  byId("case-id").textContent = state.work_order_id + " · " + handoff.id;
  byId("transfer").innerHTML = person(outgoing, handoff.accepted_by ? "Outgoing shift" : "Current owner") +
    '<span class="arrow" aria-hidden="true">→</span>' +
    person(incoming, handoff.accepted_by ? "Current owner" : "Incoming shift");

  byId("sources").innerHTML = sources.map((source) =>
    '<article class="source" id="source-' + escapeHtml(source.id) + '"><div class="source-label">' +
    '<span>' + escapeHtml(source.id) + '</span>' + escapeHtml(source.title) + '</div><p>' +
    escapeHtml(source.detail) + '</p></article>'
  ).join("");

  const badge = byId("review-status");
  const card = byId("draft-card");
  const actions = byId("review-actions");
  badge.className = "status";
  if (!handoff.draft) {
    badge.textContent = "Awaiting draft";
    card.innerHTML = '<p class="muted">Create a short note from the shift log and open work order.</p>';
    byId("review-subtitle").textContent = "Prepare the next shift’s note.";
    actions.innerHTML = button("Generate sourced draft", "draft", "primary");
  } else {
    let draft = escapeHtml(handoff.draft);
    for (const source of sources) {
      const id = escapeHtml(source.id);
      draft = draft.replaceAll("[" + id + "]", '<a href="#source-' + id + '">[' + id + ']</a>');
    }
    card.innerHTML = '<p>' + draft + '</p><span class="meta">AI draft · Revision ' + handoff.version + '</span>';
    if (!handoff.accepted_by) {
      badge.textContent = "Ready for review";
      byId("review-subtitle").textContent = "The incoming supervisor checks the exact text.";
      actions.innerHTML = button("Accept as " + escapeHtml(incoming), "accept", "primary") +
        button("Regenerate draft", "draft", "secondary");
    } else {
      badge.classList.add("review");
      badge.textContent = notes.length ? "Published" : "Accepted";
      byId("review-subtitle").textContent = "Reviewed and accepted by " + handoff.accepted_by + ".";
      actions.innerHTML = button(notes.length ? "Verify saved note" : "Publish to " + escapeHtml(state.work_order_id), "publish", "primary") +
        button("Check boundary on " + escapeHtml(state.other_order_id), "verify-boundary", "secondary");
    }
  }
  renderEvidence();
}

async function action(name) {
  if (busy || !state) return;
  busy = true;
  for (const button of document.querySelectorAll("button")) button.disabled = true;
  showNotice(name === "draft" ? "The model is drafting from both source records…" : "Working…");
  try {
    const options = {method: "POST"};
    if (name === "accept") {
      options.headers = {"Content-Type": "application/json"};
      options.body = JSON.stringify({digest: state.handoff.digest});
    }
    const path = name === "new" ? "/api/handoffs" :
      "/api/handoffs/" + encodeURIComponent(state.handoff.id) + "/" + name;
    state = await read(path, options);
    render();
    showNotice();
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    busy = false;
    for (const button of document.querySelectorAll("button")) button.disabled = false;
  }
}

byId("review-actions").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (button) action(button.dataset.action);
});
byId("rehearse").addEventListener("click", () => action("new"));

const requestedHandoff = new URLSearchParams(location.search).get("handoff");
const endpoint = requestedHandoff ? "/api/handoff?id=" + encodeURIComponent(requestedHandoff) : "/api/handoff";
read(endpoint).then((result) => {
  state = result;
  render();
}).catch((error) => showNotice(error.message, true));
