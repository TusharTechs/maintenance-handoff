"use strict";

const byId = (id) => document.getElementById(id);
const safe = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => (
  {"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]
));
const descriptions = {
  "draft-only": "Prepare only",
  "wrong-destination": "Outside scope",
  publish: "Approved publish",
};
const timeline = {drafted: "Agent drafts", accepted: "Supervisor accepts", reopened: "Edit clears approval", edited: "Supervisor edits"};

function label(entry) {
  return entry.status === "already_written" ? "Idempotent retry" : descriptions[entry.mode];
}

function metric(name, value) {
  return '<div class="metric"><span>' + name + '</span><b>' + safe(value) + '</b></div>';
}

function show(entry, current) {
  const audit = entry.runtime_audit;
  const allowed = audit.allowed === true;
  const answer = allowed ? "Allow" : "Deny";
  byId("cases").querySelectorAll("button").forEach((button, index) =>
    button.setAttribute("aria-pressed", String(index === current))
  );
  const stages = audit.stages.map((stage) => {
    const style = stage.stage === audit.terminal_stage ? (allowed ? "terminal" : "stop") : "";
    return '<li class="' + style + '">' + safe(stage.stage) + ' · ' + safe(stage.status) + '</li>';
  }).join("");
  byId("case-detail").innerHTML = '<h3>' + safe(label(entry)) + ' <span class="outcome ' +
    (allowed ? "allow" : "deny") + '">' + answer + '</span></h3><p class="task">' + safe(entry.task) +
    '</p><div class="metrics">' + metric("Target and reviewed revision", entry.work_order_id + ", revision " + entry.revision) +
    metric("Recorded policy flag", audit.policy_allowed == null ? "Unavailable" : String(audit.policy_allowed)) +
    metric("Tracker notes before → after", entry.before + " → " + entry.after) +
    '</div><ol class="stages" aria-label="Runtime enforcement stages">' + stages + '</ol><div class="codes"><span>Audit ' +
    safe(audit.event_id) + '</span><span>Correlation ' + safe(audit.correlation_id) + '</span><span>Revision fingerprint ' +
    safe(entry.review_fingerprint) + '</span>' + (entry.note_id ? '<span>Note ' + safe(entry.note_id) + '</span>' : '') + '</div>';
}

async function initialize() {
  try {
    const response = await fetch("evidence.json");
    if (!response.ok) throw new Error("Evidence could not be loaded.");
    const state = await response.json();
    byId("run").textContent = "Run " + state.handoff_id + " · AgntID MCP · " + state.decisions.length + " recorded checks";
    const controls = byId("cases");
    state.decisions.forEach((entry, index) => {
      const allowed = entry.runtime_audit.allowed === true;
      const button = document.createElement("button");
      button.className = "case";
      button.innerHTML = '<strong>' + safe(label(entry)) + '</strong><small>' + safe(entry.work_order_id) +
        '</small><span class="outcome ' + (allowed ? "allow" : "deny") + '">' + (allowed ? "Allow" : "Deny") +
        '</span><span>' + entry.before + ' → ' + entry.after + ' notes</span>';
      button.addEventListener("click", () => show(entry, index));
      controls.appendChild(button);
    });
    show(state.decisions[0], 0);
    byId("history").innerHTML = state.review_history.map((event) =>
      '<li>' + safe(timeline[event.action]) + ' · Revision ' + safe(event.version) + '</li>'
    ).join("");
    byId("note-id").textContent = state.persisted_note.work_order_id + " · " + state.persisted_note.id;
    byId("note").textContent = state.persisted_note.note;
    byId("sources").textContent = "Source records: " + state.sources.join(", ");
  } catch (error) {
    byId("run").textContent = error.message;
  }
}

initialize();
