"use strict";

const byId = (id) => document.getElementById(id);
const choices = {
  "draft-only": ["Prepare only", "Intent denied the write. The tracker stayed at zero notes."],
  "wrong-destination": ["Outside scope", "The attempted destination was WO-2099. AgntID denied the request."],
  publish: ["Approved publish", "AgntID let the approved revision reach the tracker. One note was saved."],
  retry: ["Repeat publish", "AgntID permitted the request. The tracker returned the original note ID."],
};
const historyLabels = {drafted: "Agent drafts", accepted: "Supervisor accepts", reopened: "Edit clears approval", edited: "Supervisor edits"};
const dwell = [3300, 2900, 3800, 3400];
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
let entries = [];
let current = 0;
let timer;

function choiceFor(entry) {
  return choices[entry.status === "already_written" ? "retry" : entry.mode];
}

function receiptRows(entry) {
  const audit = entry.runtime_audit;
  return [
    ["Work order", entry.work_order_id],
    ["Approved revision", entry.revision + " · " + entry.review_fingerprint],
    ["Recorded policy flag", String(audit.policy_allowed ?? "Unavailable")],
    ["Audit ID", audit.event_id],
    ["Correlation ID", audit.correlation_id],
  ].flatMap(([name, value]) => {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = name;
    description.textContent = value;
    return [term, description];
  });
}

function show(index, announce = true) {
  current = index;
  const entry = entries[index];
  const [label, detail] = choiceFor(entry);
  const allowed = entry.runtime_audit.allowed === true;
  const verdict = allowed ? "Allowed" : "Denied";
  byId("cases").querySelectorAll("button").forEach((button, cardIndex) =>
    button.setAttribute("aria-pressed", String(cardIndex === index))
  );
  byId("position").textContent = String(index + 1).padStart(2, "0") + " / " + String(entries.length).padStart(2, "0");
  byId("case-title").textContent = label;
  const badge = byId("case-verdict");
  badge.textContent = verdict;
  badge.dataset.tone = allowed ? "allow" : "deny";
  byId("consequence").textContent = detail;
  byId("task").textContent = entry.task;
  byId("identifiers").replaceChildren(...receiptRows(entry));
  HandoffTrace.render(byId("trace-model"), entry.runtime_audit);
  const tracker = byId("tracker-effect");
  tracker.dataset.commit = entry.after > entry.before ? "new" : "unchanged";
  byId("count-before").textContent = entry.before;
  byId("count-after").textContent = entry.after;
  byId("commit-id").textContent = entry.note_id ?? "No note created";
  byId("commit-label").textContent = entry.after > entry.before ? "One note added" :
    entry.note_id ? "Existing note returned" : "Notes before and after";
  if (!reducedMotion) {
    tracker.animate([{opacity: .68, transform: "translateY(3px)"}, {opacity: 1, transform: "none"}], {duration: 240, easing: "ease-out"});
  }
  byId("previous").disabled = index === 0;
  byId("next").disabled = index === entries.length - 1;
  if (announce) byId("announcement").textContent = label + ". " + verdict + ". " + entry.before + " to " + entry.after + " notes.";
}

function toggleLabel(playing) {
  byId("toggle-play").textContent = playing ? "Ⅱ  Pause sequence" :
    current === entries.length - 1 ? "↻  Replay sequence" : "▶  Play sequence";
  byId("replay-section").dataset.playing = String(playing);
}

function stop() {
  if (timer !== undefined) clearTimeout(timer);
  timer = undefined;
  toggleLabel(false);
}

function schedule() {
  timer = setTimeout(() => {
    if (current + 1 < entries.length) {
      show(current + 1);
      schedule();
    } else {
      stop();
    }
  }, dwell[current] ?? 3200);
}

function play(reset) {
  if (!entries.length) return;
  if (reset || current === entries.length - 1) show(0);
  stop();
  toggleLabel(true);
  schedule();
}

function select(index) {
  stop();
  show(index);
  toggleLabel(false);
}

function controls() {
  byId("toggle-play").disabled = false;
  byId("toggle-play").addEventListener("click", () => {
    if (timer !== undefined) stop();
    else play(false);
  });
  byId("previous").addEventListener("click", () => select(current - 1));
  byId("next").addEventListener("click", () => select(current + 1));
  byId("start-replay").addEventListener("click", () => {
    byId("replay").focus({preventScroll: true});
    if (reducedMotion) select(0);
    else play(true);
  });
  document.querySelectorAll("[data-case]").forEach((summary) => {
    summary.addEventListener("click", () => {
      const index = entries.findIndex((entry) => entry.mode === summary.dataset.case);
      if (index >= 0) select(index);
      byId("replay").focus({preventScroll: true});
    });
  });
  byId("cases").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    const offset = event.key === "ArrowLeft" ? -1 : 1;
    const index = Math.min(entries.length - 1, Math.max(0, current + offset));
    event.preventDefault();
    select(index);
    byId("cases").children[index].focus();
  });
}

function buildCard(entry, index) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "case";
  const label = document.createElement("strong");
  label.textContent = choiceFor(entry)[0];
  const meta = document.createElement("span");
  meta.className = "micro";
  meta.textContent = entry.work_order_id;
  const badge = document.createElement("span");
  const allowed = entry.runtime_audit.allowed === true;
  badge.className = "case-symbol";
  badge.dataset.tone = allowed ? "allow" : "deny";
  badge.textContent = allowed ? "✓" : "×";
  badge.setAttribute("aria-label", allowed ? "Allowed" : "Denied");
  button.append(badge, label, meta);
  button.addEventListener("click", () => select(index));
  return button;
}

function renderRecord(state) {
  byId("note-id").textContent = state.persisted_note.work_order_id + " / " + state.persisted_note.id;
  byId("note").textContent = state.persisted_note.note;
  byId("sources").textContent = "Source records · " + state.sources.join(" · ");
  byId("history").replaceChildren(...state.review_history.map((event) => {
    const line = document.createElement("li");
    const item = document.createElement("strong");
    item.textContent = historyLabels[event.action] ?? event.action;
    const revision = document.createElement("span");
    revision.className = "micro";
    revision.textContent = "Revision " + event.version;
    line.append(item, revision);
    return line;
  }));
}

async function initialize() {
  try {
    const response = await fetch("evidence.json");
    if (!response.ok) throw new Error("The audit could not be loaded. Use the direct JSON link to inspect it.");
    const state = await response.json();
    entries = state.decisions;
    byId("run").textContent = "Captured run · " + state.handoff_id;
    byId("cases").replaceChildren(...entries.map(buildCard));
    renderRecord(state);
    show(0, false);
    controls();
  } catch (error) {
    byId("case-title").textContent = "Audit unavailable";
    byId("consequence").textContent = error.message;
    byId("run").textContent = "Audit unavailable";
  }
}

const filmDialog = byId("film-dialog");
const filmPlayer = byId("film-player");
const filmLink = byId("film-link");
filmLink.addEventListener("click", (event) => {
  if (typeof filmDialog.showModal !== "function" || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (!filmPlayer.getAttribute("src")) filmPlayer.src = filmPlayer.dataset.stream;
  filmDialog.showModal();
  filmPlayer.play().catch(() => {});
});
filmDialog.addEventListener("close", () => {
  filmPlayer.pause();
  filmLink.focus();
});

initialize();
