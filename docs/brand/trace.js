"use strict";

const HandoffTrace = (() => {
  const stages = [
    ["intent", "Intent"], ["policy", "Policy"], ["credentials", "Credentials"],
    ["transport", "Transport"], ["upstream", "Work orders"],
  ];
  const symbols = {passed: "✓", terminal: "✓", denied: "×", failed: "!", pending: "·"};
  const labels = {passed: "Passed", terminal: "Completed", denied: "Denied", failed: "Failed", pending: "Not run"};

  function render(container, audit) {
    const path = document.createElement("ol");
    path.className = "trace-flow";
    path.setAttribute("aria-label", "AgntID enforcement stages");
    for (const [key, name] of stages) {
      const observed = audit?.stages?.find((stage) => stage.stage === key)?.status;
      let state = "pending";
      if (observed === "denied") state = "denied";
      if (observed === "passed") state = audit.terminal_stage === key ? "terminal" : "passed";
      if (observed && !["denied", "passed", "not-run"].includes(observed)) state = "failed";
      const step = document.createElement("li");
      step.dataset.state = state;
      const symbol = document.createElement("span");
      symbol.className = "trace-node";
      symbol.setAttribute("aria-hidden", "true");
      symbol.textContent = symbols[state];
      const title = document.createElement("span");
      title.className = "trace-label";
      title.textContent = name;
      const message = document.createElement("span");
      message.className = "trace-status";
      message.textContent = audit ? labels[state] : "Awaiting";
      step.append(symbol, title, message);
      path.append(step);
    }
    container.replaceChildren(path);
  }

  return {render};
})();
