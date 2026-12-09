const detail = document.querySelector("#detail");
const status = document.querySelector("#form-status");
const controls = Array.from(document.querySelectorAll("button"));

function element(tag, content, style) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (style) node.className = style;
  return node;
}

async function request(url, body, format) {
  const response = await fetch(url, {method: "POST", body, headers: format ? {"X-Format": format} : {}});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function show(decision) {
  const labels = {
    ask_for_reference: "Ask for an invoice reference", reconcile_payment: "Reconcile payment",
    hold_payment: "Verify payment details", hold_dispute: "Hold disputed invoice",
    hold_promise: "Wait on payment promise", hold_mismatch: "Verify invoice details",
    hold_not_due: "Wait until due", hold_reconciled: "Invoice already reconciled", draft_reminder: "Draft reminder", hold_message: "Review customer message"
  };
  const match = decision.match;
  const action = element("div", "", "action");
  action.append(element("h2", labels[decision.action]), element("p", decision.reason),
    element("p", (match.invoice_id || "No confident match") + " · Match score " + match.confidence.toFixed(2)));
  const proof = element("details", "", "section-gap");
  proof.append(element("summary", "Extracted fields, candidate matches and decision JSON"),
    element("pre", JSON.stringify(decision, null, 2)));
  detail.replaceChildren(action, element("h3", "Source evidence"), element("pre", decision.source_excerpt));

  if (decision.draft_message) {
    const guard = decision.guard;
    detail.append(element("h3", decision.state === "approved" ? "Mock outbox message" : "Proposed reply"),
      element("p", decision.draft_message),
      element("p", "SIE guard: " + guard.status +
        (guard.status === "unavailable" ? ". Approval is blocked until a live guard passes." : "")));
  }
  if (decision.ledger_update) {
    detail.append(element("p", "Mock ledger updated: invoice reconciled, balance ₹0."));
  }
  const buttons = element("div", "", "actions");
  if (decision.ready_for_approval && decision.state === "proposed") {
    const approve = element("button", "Approve and save", "primary");
    approve.addEventListener("click", async () => {
      approve.disabled = true;
      try {
        show(await request("/api/approve/" + decision.id));
      } catch (error) {
        status.textContent = error.message;
        approve.disabled = false;
      }
    });
    buttons.append(approve);
  }
  const download = element("button", "Export JSON", "primary");
  download.addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(decision, null, 2)], {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "payfollow-" + decision.action + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  buttons.append(download);
  detail.append(buttons, proof);
}

async function run(url, body, format) {
  controls.forEach(button => { button.disabled = true; });
  status.textContent = "Analyzing source and checking any outgoing reply…";
  detail.replaceChildren(element("h2", "Analysis in progress"));
  try {
    show(await request(url, body, format));
    status.textContent = "Analysis complete.";
  } catch (error) {
    status.textContent = error.message;
    detail.replaceChildren(element("h2", "Analysis could not finish"));
  } finally {
    controls.forEach(button => { button.disabled = false; });
  }
}

document.querySelectorAll("[data-case]").forEach(button => {
  button.addEventListener("click", () => run("/api/sample/" + button.dataset.case));
});
document.querySelector("#upload-form").addEventListener("submit", event => {
  event.preventDefault();
  const file = document.querySelector("#upload").files[0];
  if (file) run("/api/analyze", file, file.name.split(".").pop().toLowerCase());
});
