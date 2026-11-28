"use strict";

const byId = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => (
  {"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]
));

const cases = [
  {mode: "draft-only", title: "Prepare-only task", subtitle: "Same order · WO-1042"},
  {mode: "wrong-destination", title: "Other work order", subtitle: "Outside scope · WO-2099"},
  {mode: "publish", title: "Approved publication", subtitle: "Reviewed order · WO-1042"},
];
const outcomes = {
  written: ["Allow", "allow", "AgntID"],
  already_written: ["Allow", "allow", "AgntID"],
  runtime_rejected: ["Deny", "deny", "AgntID"],
  application_rejected: ["App blocked", "deny", "Handoff desk"],
  pending: ["In progress", "pending", "Original request"],
  unverified: ["Unverified", "", "Incomplete evidence"],
};

let state;
let busy = false;
let editing = false;
let worksite;
let traceRequest;

async function read(url, options) {
  const response = await fetch(url, options);
  if (response.status === 401) location.assign("/signin");
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error ?? "This action could not be completed.");
  return result;
}

function post(body) {
  const headers = {};
  if (worksite?.csrf) headers["X-CSRF-Token"] = worksite.csrf;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  return {method: "POST", headers, body: body === undefined ? undefined : JSON.stringify(body)};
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
  return '<button type="button" class="' + style + '" data-action="' + action + '">' + escapeHtml(text) + '</button>';
}

function linkSources(text, sources) {
  let result = escapeHtml(text);
  for (const source of sources) {
    const id = escapeHtml(source.id);
    result = result.replaceAll("[" + id + "]", '<a href="#source-' + id + '">[' + id + ']</a>');
  }
  return result;
}

function modeFor(entry) {
  return entry.mode ?? (entry.work_order_id === state.other_order_id ? "wrong-destination" : "publish");
}

function caseReceipt(scenario) {
  const rows = state.decisions.filter((entry) => modeFor(entry) === scenario.mode);
  return scenario.mode === "publish" ? rows.find((entry) => entry.status === "written") ?? rows.at(-1) : rows.at(-1);
}

function selectedReceipt() {
  return state.decisions.find((entry) => entry.request_id === traceRequest) ??
    state.decisions.findLast((entry) => entry.status === "written") ?? state.decisions.at(-1);
}

function tracePurpose(entry) {
  if (entry.status === "already_written") return "Repeat publish";
  if (entry.status === "written" && entry.reconciled_at) return "Recovered original publication";
  return cases.find((item) => item.mode === modeFor(entry))?.title;
}

function renderCases() {
  byId("cases").innerHTML = cases.map((scenario) => {
    const result = caseReceipt(scenario);
    const [label, tone] = result ? (outcomes[result.status] ?? outcomes.unverified) : ["Awaiting run", ""];
    const count = result ? '<b>' + result.before + ' → ' + (result.after ?? "—") + '</b> tracker notes' : 'No recorded decision';
    const control = result ? 'button type="button" aria-controls="live-monitor" data-trace="' +
      escapeHtml(result.request_id) + '" aria-pressed="' + (result === selectedReceipt()) + '"' : 'article';
    return '<' + control + ' class="case"><span class="case-head"><strong>' + scenario.title + '</strong>' +
      '<span class="status ' + tone + '">' + label + '</span></span><span class="case-subtitle">' + scenario.subtitle +
      '</span><span class="case-result">' + count + '</span>' + (result ? '</button>' : '</article>');
  }).join("");
}

function renderReceipt(entry) {
  const audit = entry.runtime_audit;
  const auditFields = audit ? '<dt>Runtime event</dt><dd>' + escapeHtml(audit.event_id) +
    '</dd><dt>Correlation ID</dt><dd>' + escapeHtml(audit.correlation_id) +
    '</dd><dt>Terminal stage</dt><dd>' + escapeHtml(audit.terminal_stage) +
    '</dd><dt>Policy</dt><dd>' + escapeHtml(audit.policy) + '</dd>' +
    (audit.policy_allowed == null ? '' : '<dt>Recorded policy flag</dt><dd>' + escapeHtml(audit.policy_allowed) + '</dd>') : '';
  const stages = audit?.stages?.length ? '<ol class="audit-stages">' + audit.stages.map((step) =>
    '<li><span>' + escapeHtml(step.stage) + '</span><b>' + escapeHtml(step.status) + '</b></li>'
  ).join("") + '</ol>' : '';
  const revision = entry.revision ? '<dt>Reviewed revision</dt><dd>' + escapeHtml(entry.revision) +
    ' · ' + escapeHtml(entry.review_fingerprint) + '</dd>' : '';
  const recovered = entry.reconciled_at ? '<dt>Receipt checked</dt><dd>' + escapeHtml(new Date(entry.reconciled_at).toLocaleString()) + '</dd>' : '';
  return '<details class="receipt"><summary>Inspect receipt</summary><p class="task">' + escapeHtml(entry.task) +
    '</p>' + stages + '<dl><dt>Request ID</dt><dd>' + escapeHtml(entry.request_id) +
    '</dd><dt>Task ID</dt><dd>' + escapeHtml(entry.task_id) + '</dd><dt>Action</dt><dd>' +
    escapeHtml(entry.tool) + '</dd>' + revision + auditFields + recovered + '</dl></details>';
}

function renderLiveTrace(pending = false) {
  const entry = selectedReceipt();
  const label = pending ? "Checking work-order action" : entry ? tracePurpose(entry) : "Awaiting work-order action";
  byId("live-caption").textContent = label;
  const verdict = byId("live-verdict");
  const [outcome, tone] = entry ? (outcomes[entry.status] ?? outcomes.unverified) : ["Ready", ""];
  verdict.textContent = pending ? "In progress" : outcome;
  verdict.dataset.tone = pending ? "pending" : tone;
  const tracker = byId("live-tracker");
  tracker.dataset.committed = String(!pending && entry?.status === "written");
  byId("live-effect").textContent = pending ? "…" : entry ? entry.before + " → " + (entry.after ?? "—") : "—";
  byId("live-note").textContent = pending ? "Awaiting tracker read" : entry?.note_id ?? "No verified write";
  HandoffTrace.render(byId("live-trace"), pending ? null : entry?.runtime_audit);
}

function renderEvidence() {
  const {decisions, notes, handoff} = state;
  byId("note-count").textContent = notes.length + (notes.length === 1 ? " saved note" : " saved notes");
  const exportLink = byId("export");
  exportLink.hidden = decisions.length === 0;
  byId("refresh-delivery").hidden = !notes.some((note) => note.cmms_status && note.cmms_status !== "confirmed");
  exportLink.href = "/api/handoffs/" + encodeURIComponent(handoff.id) + "/evidence";
  const originalWrite = verifiedReceipt(notes.at(-1));
  const signedExport = byId("export-signed");
  signedExport.hidden = originalWrite?.status !== "written" || originalWrite.request_id !== notes.at(-1)?.request_id;
  signedExport.href = "/api/handoffs/" + encodeURIComponent(handoff.id) + "/signed-receipt";
  byId("cases").hidden = state.capabilities?.checks === false;
  if (!byId("cases").hidden) renderCases();
  renderLiveTrace();
  const rows = decisions.map((entry) => {
    const [label, style, source] = outcomes[entry.status] ?? outcomes.unverified;
    const purpose = tracePurpose(entry);
    return '<tr><td><button class="trace-link" type="button" aria-controls="live-monitor" data-trace="' +
      escapeHtml(entry.request_id) + '" aria-pressed="' + (entry === selectedReceipt()) + '">' +
      escapeHtml(purpose) + '</button><small class="work-id">' +
      escapeHtml(entry.work_order_id) + '</small></td><td><span class="status ' + style + '">' +
      label + '</span><small>' + source + '</small></td><td><b>' + entry.before + ' → ' + (entry.after ?? "—") +
      '</b><small>' + escapeHtml(entry.note_id ?? "No verified note ID") + '</small></td><td>' + escapeHtml(entry.detail) +
      renderReceipt(entry) + '</td></tr>';
  }).join("");
  const deliveryLabels = {queued: "Queued for MaintainX", sending: "Sending to MaintainX", confirmed: "Confirmed in MaintainX",
    rejected: "MaintainX rejected delivery", reconcile: "MaintainX delivery needs verification"};
  const ledger = notes.map((note) => {
    const delivery = deliveryLabels[note.cmms_status];
    const deliveryDetails = delivery ? '<p class="delivery"><span class="status">' + escapeHtml(delivery) + '</span> ' +
      escapeHtml(note.cmms_comment_id ? "Comment #" + note.cmms_comment_id : note.cmms_detail) + '</p>' :
      state.capabilities?.external_delivery && verifiedReceipt(note)
        ? '<p class="delivery"><span class="status">MaintainX delivery needs review</span> No delivery was scheduled for this note.</p>' : '';
    return '<article class="saved-note"><h3>Tracker record <span class="note-id">' +
      escapeHtml(note.work_order_id) + ' · ' + escapeHtml(note.id) + '</span></h3><p>' +
      linkSources(note.note, state.sources) + '</p>' + deliveryDetails + '</article>';
  }).join("");
  byId("evidence").innerHTML = (rows ? '<div class="table-wrap"><table><thead><tr><th>Task and target</th>' +
    '<th>Decision</th><th>Notes before → after</th><th>Evidence</th></tr></thead><tbody>' + rows +
    '</tbody></table></div>' : '') + ledger;
}

function renderHistory() {
  const names = {drafted: "Source-linked draft prepared", edited: "Supervisor edited draft",
    manual: "Supervisor wrote draft", reopened: "Approval cleared by edit", accepted: "Incoming supervisor accepted"};
  const history = state.review_history ?? [];
  byId("history").innerHTML = history.length ? '<ol class="history-list">' + history.map((event) => {
    const timing = event.duration_ms == null ? "" : " · " + (event.duration_ms / 1000).toFixed(1) + " s drafting";
    const when = new Date(event.created_at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
    return '<li><span class="history-point"></span><span><b>' + escapeHtml(names[event.action]) + '</b><small>' +
      escapeHtml(event.actor) + ' · Revision ' + escapeHtml(event.version) + escapeHtml(timing) +
      '</small></span><time datetime="' + escapeHtml(event.created_at) + '">' + escapeHtml(when) + '</time></li>';
  }).join("") + '</ol>' : '<p class="empty">Drafting, edits, and approvals appear here.</p>';
}

function revisionDiff(previous, current) {
  const before = previous.split(/\s+/);
  const after = current.split(/\s+/);
  let prefix = 0;
  let suffix = 0;
  const shared = Math.min(before.length, after.length);
  while (prefix < shared && before[prefix] === after[prefix]) prefix += 1;
  while (suffix < shared - prefix && before.at(-1 - suffix) === after.at(-1 - suffix)) suffix += 1;
  function highlight(words, tag) {
    const changed = words.slice(prefix, words.length - suffix);
    return [
      escapeHtml(words.slice(0, prefix).join(" ")),
      changed.length ? "<" + tag + ">" + escapeHtml(changed.join(" ")) + "</" + tag + ">" : "",
      escapeHtml(words.slice(words.length - suffix).join(" ")),
    ].filter(Boolean).join(" ");
  }
  return [highlight(before, "del"), highlight(after, "ins")];
}

function renderRevisionChanges(handoff, event) {
  const previous = state.review_history.findLast((item) => item.version < handoff.version && item.detail);
  if (!previous || !["edited", "reopened"].includes(event?.action)) return "";
  const [before, after] = revisionDiff(previous.detail, handoff.draft);
  return '<details class="revision-changes"><summary>Compare with revision ' + previous.version +
    '</summary><div class="revision-grid"><div><b>Previous draft</b><p>' + before +
    '</p></div><div><b>Current draft</b><p>' + after + '</p></div></div></details>';
}

function verifiedReceipt(note) {
  if (!note) return null;
  return state.decisions.find((entry) => entry.note_id === note.id && entry.status === "written") ??
    state.decisions.findLast((entry) => entry.note_id === note.id && entry.status === "already_written");
}

function originalPublication(note) {
  if (note) return state.decisions.find((entry) => entry.request_id === note.request_id);
  return state.decisions.findLast((entry) => entry.mode === "publish" && entry.revision === state.handoff.version);
}

function renderWorkflow() {
  const {handoff, notes} = state;
  const done = [!!handoff.draft, !!handoff.accepted_by, !!verifiedReceipt(notes.at(-1))];
  const next = done.indexOf(false);
  byId("workflow-steps").innerHTML = ["Draft", "Accept", "Publish"].map((label, index) =>
    '<li class="' + (done[index] ? "done" : "") + '"' + (next === index ? ' aria-current="step"' : '') + '>' +
    '<span aria-hidden="true">' + (done[index] ? "✓" : "○") + '</span>' + label + '</li>'
  ).join("");
}

function renderReview() {
  const {handoff, incoming, notes, sources} = state;
  const badge = byId("review-status");
  const card = byId("draft-card");
  const actions = byId("review-actions");
  const subtitle = byId("review-subtitle");
  const {draft: canDraft, review: canReview, checks} = state.capabilities ?? {draft: true, review: true, checks: true};
  badge.className = "status";

  if (editing) {
    badge.textContent = handoff.draft ? "Editing" : "Writing draft";
    subtitle.textContent = (handoff.draft ? "Edit" : "Write") + " the note as " + incoming + ".";
    card.innerHTML = '<label for="draft-edit">Work-order note</label><textarea id="draft-edit" maxlength="750" ' +
      'aria-describedby="edit-help">' + escapeHtml(handoff.draft) + '</textarea><p class="meta" id="edit-help">' +
      (handoff.accepted_by ? "Saving changed text clears the current approval. " : "") +
      'Include both source citations, ' + sources.map((source) => '[' + escapeHtml(source.id) + ']').join(' and ') + '.</p>';
    actions.innerHTML = button(handoff.draft ? "Save revision" : "Save draft", "save-edit", "primary") +
      button("Cancel", "cancel-edit", "secondary");
    return;
  }
  if (!handoff.draft) {
    badge.textContent = "Awaiting draft";
    card.innerHTML = '<p class="muted">Generate a short note from the two source records.</p>';
    subtitle.textContent = "Prepare the next shift’s follow-up.";
    actions.innerHTML = (canDraft ? button("Generate sourced draft", "draft", "primary") :
      '<span class="muted">An assigned supervisor can prepare this note.</span>') +
      (!checks && canReview ? button("Write note manually", "edit", "secondary") : "");
    return;
  }
  const revisionEvent = state.review_history?.findLast((entry) =>
    entry.version === handoff.version && entry.action !== "accepted"
  );
  const origins = {drafted: "AI draft", manual: "Supervisor draft", edited: "Supervisor edit", reopened: "Supervisor edit"};
  const origin = origins[revisionEvent?.action] ?? "Review record";
  card.innerHTML = '<p>' + linkSources(handoff.draft, sources) + '</p><span class="meta">Revision ' +
    handoff.version + ' · ' + origin + '</span>' + renderRevisionChanges(handoff, revisionEvent);
  if (!handoff.accepted_by) {
    badge.textContent = "Needs approval";
    subtitle.textContent = "The incoming supervisor checks the exact text.";
    actions.innerHTML = (canReview ? button("Accept as " + incoming, "accept", "primary") +
      button("Edit draft", "edit", "secondary") : '') + (canDraft ? button("Regenerate", "draft", "secondary") : '');
    return;
  }
  badge.classList.add("review");
  const note = notes.at(-1);
  const original = originalPublication(note);
  const verified = !!verifiedReceipt(note);
  const unresolved = original && ["pending", "unverified"].includes(original.status) && !verified;
  badge.textContent = verified ? "Publication verified" : unresolved || note ? "Check publication" : "Accepted";
  subtitle.textContent = "Revision " + handoff.version + " accepted by " + handoff.accepted_by + ".";
  const receiptControl = button(verified ? "View verified receipt" : "Check original receipt",
    verified ? "view-receipt" : "reconcile-publication", "primary");
  const publishControl = !note && original?.status !== "pending" ?
    button(unresolved ? "Retry approved publication" : "Publish to " + state.work_order_id, "publish", unresolved ? "secondary" : "primary") : "";
  actions.innerHTML = ((unresolved && canReview) || verified ? receiptControl : "") +
    (canReview ? publishControl + (!note && original?.status !== "pending" ? button("Edit accepted draft", "edit", "secondary") : "") : "") +
    (checks ? '<div class="scope-actions"><span>Live scope checks</span>' +
    (verified ? button("Repeat publish", "publish", "secondary") : "") +
    button("Test prepare-only task", "verify-draft", "secondary") +
    button("Test other work order", "verify-boundary", "secondary") + '</div>' : '');
  if (unresolved) {
    const ledger = note ? "Note saved locally" : "No note observed";
    const runtime = original.runtime_audit ? "AgntID event unmatched" : "AgntID receipt pending";
    card.insertAdjacentHTML("beforeend", '<div class="receipt-hint"><strong>Publication receipt incomplete</strong>' +
      '<div class="receipt-facts"><span>Tracker · ' + ledger + '</span><span>Runtime · ' + runtime + '</span></div>' +
      '<p>Check the original attempt without sending another append.</p></div>');
  } else if (note && !verified) {
    card.insertAdjacentHTML("beforeend", '<div class="receipt-hint"><strong>Publication receipt unavailable</strong>' +
      '<p>The note is saved locally. Ask the worksite owner to review the audit before sending it elsewhere.</p></div>');
  }
}

function selectTrace(requestId) {
  traceRequest = requestId;
  byId("desk").querySelectorAll("button[data-trace]").forEach((button) =>
    button.setAttribute("aria-pressed", String(button.dataset.trace === requestId))
  );
  renderLiveTrace();
}

function render() {
  const {handoff, sources, outgoing, incoming} = state;
  byId("case-id").textContent = state.work_order_id + " · " + handoff.id;
  byId("case-title").textContent = state.title;
  byId("case-area").textContent = state.area.toUpperCase();
  byId("transfer").innerHTML = person(outgoing, handoff.accepted_by ? "Outgoing shift" : "Current owner") +
    '<span class="arrow" aria-hidden="true">→</span>' +
    person(incoming, handoff.accepted_by ? "Current owner" : "Incoming shift");
  byId("sources").innerHTML = sources.map((source) =>
    '<article class="source" id="source-' + escapeHtml(source.id) + '"><div class="source-label">' +
    '<span>' + escapeHtml(source.id) + '</span>' + escapeHtml(source.title) + '</div><p>' +
    escapeHtml(source.detail) + '</p></article>'
  ).join("");
  renderWorkflow();
  renderReview();
  renderEvidence();
  renderHistory();
}

function updateUrl() {
  const url = new URL(location.href);
  url.searchParams.set("handoff", state.handoff.id);
  history.replaceState(null, "", url);
}

async function action(name) {
  if (busy || !state) return;
  if (name === "edit" || name === "cancel-edit") {
    editing = name === "edit";
    renderReview();
    if (editing) byId("draft-edit").focus();
    return;
  }
  const currentNote = state.notes.at(-1);
  if (name === "view-receipt") {
    const verified = verifiedReceipt(currentNote);
    selectTrace(verified?.request_id);
    byId("proof-title").focus({preventScroll: true});
    byId("proof-title").scrollIntoView();
    return;
  }
  let body;
  if (name === "accept" || name === "save-edit") {
    body = {digest: state.handoff.digest};
    if (name === "save-edit") body.draft = byId("draft-edit").value;
  }
  if (name === "reconcile-publication") {
    body = {request_id: originalPublication(currentNote).request_id};
  }

  const focusedAction = document.activeElement?.dataset?.action === name;
  busy = true;
  const controls = document.querySelectorAll("#rehearse, #review-actions button, #draft-edit, button[data-trace]");
  for (const control of controls) control.disabled = true;
  let message = "Updating the handoff…";
  if (name === "draft") message = "Generating the note from both source records…";
  const runtimeAction = ["publish", "verify-draft", "verify-boundary", "reconcile-publication"].includes(name);
  if (runtimeAction) {
    message = name === "reconcile-publication" ? "Checking the original AgntID and tracker receipts…" :
      "Waiting for AgntID and checking the tracker…";
    renderLiveTrace(true);
  }
  showNotice(message);
  byId("notice").dataset.busy = "true";
  try {
    const route = name === "save-edit" ? (state.handoff.draft ? "edit" : "manual-draft") : name;
    const path = name === "new" ? "/api/handoffs" :
      "/api/handoffs/" + encodeURIComponent(state.handoff.id) + "/" + route;
    const previous = state.handoff;
    state = await read(path, post(body));
    if (runtimeAction) traceRequest = body?.request_id ?? state.decisions.at(-1)?.request_id;
    if (name === "new") traceRequest = undefined;
    editing = false;
    updateUrl();
    render();
    const reopened = name === "save-edit" && previous.accepted_by && !state.handoff.accepted_by;
    const latest = runtimeAction ? selectedReceipt() : null;
    const decision = latest ? (outcomes[latest.status] ?? outcomes.unverified)[0] : "";
    const needsCheck = latest && ["pending", "unverified"].includes(latest.status);
    const recovered = name === "reconcile-publication" && latest?.status === "written";
    showNotice(reopened ? "Approval cleared. Accept the new revision before publication." :
      needsCheck ? "Publication status is still unverified. " + latest.detail :
        recovered ? "Original publication verified · " + latest.note_id + ". No append was sent." :
          latest ? decision + " · " + (latest.note_id ?? "No note created") + ". Inspect the AgntID trace below." : "");
    if (focusedAction) {
      const next = byId("review-actions").querySelector('button[data-action="' + name + '"]')
        ?? byId("review-actions").querySelector("button");
      next?.focus({preventScroll: true});
    }
    if (name === "new") window.scrollTo({top: 0});
  } catch (error) {
    if (runtimeAction) {
      const current = await read("/api/handoff?id=" + encodeURIComponent(state.handoff.id)).catch(() => null);
      if (current) {
        state = current;
        traceRequest = originalPublication(state.notes.at(-1))?.request_id;
        render();
      } else {
        renderLiveTrace();
      }
    }
    showNotice(error.message, true);
  } finally {
    busy = false;
    byId("notice").dataset.busy = "false";
    for (const control of controls) control.disabled = false;
  }
}

byId("review-actions").addEventListener("click", (event) => {
  const target = event.target.closest("button[data-action]");
  if (target) action(target.dataset.action);
});
byId("desk").addEventListener("click", (event) => {
  const selector = event.target.closest("button[data-trace]");
  if (!selector || busy) return;
  selectTrace(selector.dataset.trace);
});
byId("rehearse").addEventListener("click", () => action("new"));
byId("refresh-delivery").addEventListener("click", async () => {
  if (busy || editing) return;
  const control = byId("refresh-delivery");
  busy = true;
  control.disabled = true;
  try {
    state = await read("/api/handoff?id=" + encodeURIComponent(state.handoff.id));
    renderEvidence();
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    busy = false;
    control.disabled = false;
  }
});
byId("signout").addEventListener("click", async () => {
  try {
    await read("/api/signout", post());
    location.assign("/signin");
  } catch (error) {
    if (state) showNotice(error.message, true);
    else showQueueError(error.message);
  }
});

function showQueueError(message) {
  const notice = byId("queue-notice");
  notice.textContent = message;
  notice.hidden = false;
  notice.classList.add("error");
}

function renderQueue() {
  byId("worksite-view").hidden = false;
  byId("desk").hidden = true;
  byId("worksite-name").textContent = worksite.site;
  byId("worksite-viewer").textContent = "Signed in as " + worksite.viewer;
  byId("create-case").hidden = !worksite.can_create;
  byId("export-metrics").hidden = !worksite.can_create;
  byId("skip-app").href = "#worksite-view";
  byId("search-label").hidden = worksite.cases.length < 2;
  renderQueueList();

  if (!worksite.can_create) return;
  const form = byId("case-form");
  const option = (value, label) => '<option value="' + escapeHtml(value) + '">' + escapeHtml(label) + '</option>';
  const supervisors = '<option value="">Choose a supervisor</option>' + worksite.supervisors.map((person) => option(person.id, person.name)).join("");
  form.elements.work_order_id.innerHTML = '<option value="">Choose a work order</option>' + worksite.work_orders.map((id) => option(id, id)).join("");
  form.elements.outgoing_subject.innerHTML = supervisors;
  form.elements.incoming_subject.innerHTML = supervisors;
}

function renderQueueList() {
  const query = byId("search-handoffs").value.trim().toLocaleLowerCase();
  const results = worksite.cases.filter((item) =>
    [item.title, item.work_order_id, item.area].some((value) => value.toLocaleLowerCase().includes(query))
  );
  byId("worksite-cases").innerHTML = results.length ? '<ul class="case-queue">' + results.map((item) =>
    '<li><a href="?handoff=' + encodeURIComponent(item.id) + '"><b>' + escapeHtml(item.title) + '</b><small>' +
    escapeHtml(item.work_order_id) + ' · ' + escapeHtml(item.area) + '</small></a><span class="status">' +
    escapeHtml(item.status) + '</span></li>'
  ).join("") + '</ul>' : '<p class="empty" role="status">' +
    (query ? "No recent handoffs match your search." : "No handoffs are assigned yet.") + '</p>';
}

byId("search-handoffs").addEventListener("input", renderQueueList);

byId("create-case").addEventListener("click", () => {
  byId("intake").hidden = false;
  byId("case-form").elements.title.focus();
});
byId("cancel-intake").addEventListener("click", () => { byId("intake").hidden = true; });
byId("case-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  const submit = event.submitter;
  if (submit) submit.disabled = true;
  try {
    const result = await read("/api/worksite/handoffs", post(Object.fromEntries(new FormData(event.currentTarget))));
    location.assign("?handoff=" + encodeURIComponent(result.handoff.id));
  } catch (error) {
    showQueueError(error.message);
  } finally {
    busy = false;
    if (submit) submit.disabled = false;
  }
});

const requestedHandoff = new URLSearchParams(location.search).get("handoff");
const endpoint = requestedHandoff ? "/api/handoff?id=" + encodeURIComponent(requestedHandoff) : "/api/handoff";
async function openDesk() {
  worksite = await read("/api/worksite");
  if (worksite.profile === "pilot") {
    byId("environment-label").textContent = worksite.site;
    byId("desk-label").textContent = worksite.site;
    byId("footer-context").textContent = "Private worksite";
    byId("rehearse").hidden = true;
    byId("signout").hidden = false;
    byId("queue-link").hidden = false;
    if (!requestedHandoff) return renderQueue();
  }
  state = await read(endpoint);
  updateUrl();
  render();
}

openDesk().catch((error) => showNotice(error.message, true));
