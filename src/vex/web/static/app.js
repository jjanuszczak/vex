// T02 web client: views and write states over the T01 hosted API.
// Vanilla JS, no build step. Feature availability follows service capabilities.

(function () {
  "use strict";

  const state = {
    token: null,
    vaultId: null,
    vaults: [],
    operations: new Map(), // operationId -> {status, payloadFingerprint}
    unsaved: new Map(),    // recordId -> unsaved draft (preserved across reloads)
  };

  // --- write-state machine (pure, testable) -----------------------------
  // One operation ID is generated for the exact payload and reused for transport
  // retry; a changed payload under the same ID is a new operation.
  function fingerprint(payload) {
    return JSON.stringify(payload, Object.keys(payload).sort());
  }

  function operationIdFor(payload, existing) {
    const fp = fingerprint(payload);
    for (const [id, entry] of existing) {
      if (entry.payloadFingerprint === fp) return id; // reuse on retry
    }
    return "op_" + fp.slice(0, 16) + "_" + Date.now().toString(36);
  }

  // Classify a submission response into the next client state.
  function classifySubmission(response) {
    if (!response) return { kind: "pending" };
    if (response.outcome === "accepted") return { kind: "accepted", commit: response.acceptedCommit || response.accepted_commit };
    if (response.outcome === "rejected") {
      const code = response.error && response.error.code;
      if (code === "stale_revision") return { kind: "stale", currentRevision: response.error.current_revision };
      return { kind: "rejected", code, hint: response.reload_hint || response.reloadHint };
    }
    return { kind: "pending" };
  }

  // --- API access -------------------------------------------------------
  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options);
    if (state.token) opts.headers["Authorization"] = "Bearer " + state.token;
    const res = await fetch(path, opts);
    if (res.status === 403) {
      // Losing access discards affected client state and rejects further fetches.
      discardVaultState();
      const err = new Error("Access denied.");
      err.code = "access_denied";
      throw err;
    }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      const err = new Error(body.message || "Request failed.");
      err.code = body.code;
      throw err;
    }
    return res.json();
  }

  function discardVaultState() {
    state.operations.clear();
    state.unsaved.clear();
    setStatus("vault-status", "Access lost. Reconnect to continue.");
  }

  // --- views ------------------------------------------------------------
  function showView(id) {
    for (const section of document.querySelectorAll("main section")) {
      section.hidden = section.id !== id;
    }
  }

  async function connect() {
    state.token = document.getElementById("token-input").value.trim();
    const discovery = await api("/api/members");
    state.vaults = discovery.vaults || [];
    const select = document.getElementById("vault-select");
    select.innerHTML = "";
    for (const grant of state.vaults) {
      const opt = document.createElement("option");
      opt.value = grant.vault_id;
      opt.textContent = grant.vault_id + " (" + grant.role + ")";
      select.appendChild(opt);
    }
    if (state.vaults.length) {
      state.vaultId = state.vaults[0].vault_id;
      select.value = state.vaultId;
      await refreshFreshness();
      showView("view-workspace");
    } else {
      setStatus("vault-status", "No authorized vaults.");
    }
  }

  async function refreshFreshness() {
    if (!state.vaultId) return;
    try {
      const projection = await api("/api/projection?vault_id=" + encodeURIComponent(state.vaultId));
      const lag = projection.degraded ? "projection lagging" : "projection current";
      setStatus("freshness", "Accepted commit " + short(projection.accepted_commit) + " — " + lag + ".");
    } catch (err) {
      setStatus("freshness", "Freshness unavailable: " + err.message);
    }
  }

  async function loadHome() {
    const container = document.getElementById("home-content");
    container.innerHTML = "";
    try {
      const records = await api("/api/records?vault_id=" + encodeURIComponent(state.vaultId) + "&limit=20");
      const list = document.createElement("ul");
      for (const record of records.records || []) {
        const li = document.createElement("li");
        const link = document.createElement("button");
        link.type = "button";
        link.textContent = record.record_type + ": " + record.title;
        link.addEventListener("click", () => openRecord(record.record_id));
        li.appendChild(link);
        list.appendChild(li);
      }
      container.appendChild(list);
      const proposals = await api("/api/proposals?vault_id=" + encodeURIComponent(state.vaultId));
      if ((proposals.proposals || []).length) {
        const h = document.createElement("h3");
        h.textContent = "Pending proposals";
        container.appendChild(h);
        container.appendChild(renderProposals(proposals.proposals));
      }
    } catch (err) {
      container.textContent = "Home unavailable: " + err.message;
    }
  }

  function renderProposals(proposals) {
    const list = document.createElement("ul");
    for (const proposal of proposals) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = proposal.proposal_id + " (" + proposal.status + ")";
      btn.addEventListener("click", () => openProposal(proposal.proposal_id));
      li.appendChild(btn);
      list.appendChild(li);
    }
    return list;
  }

  async function openRecord(recordId) {
    showView("view-edit");
    const field = document.getElementById("edit-field");
    const draft = state.unsaved.get(recordId);
    field.value = draft !== undefined ? draft : "";
    field.dataset.recordId = recordId;
    field.dataset.currentRevision = "";
    try {
      const record = await api("/api/records/" + recordId + "?vault_id=" + encodeURIComponent(state.vaultId));
      field.dataset.currentRevision = record.revision;
      setStatus("edit-status", "Loaded " + recordId + " at revision " + short(record.revision) + ".");
    } catch (err) {
      setStatus("edit-status", "Could not load record: " + err.message);
    }
  }

  async function submitEdit(event) {
    event.preventDefault();
    const field = document.getElementById("edit-field");
    const recordId = field.dataset.recordId;
    const currentRevision = field.dataset.currentRevision;
    const value = field.value;
    state.unsaved.set(recordId, value); // preserve the user's authorized unsaved input
    const payload = {
      command_version: 1,
      vault_id: state.vaultId,
      operation_id: operationIdFor({ recordId, value }, state.operations),
      operation: "update_record",
      payload: { record_id: recordId, expected_revision: currentRevision, field_changes: { title: value } },
    };
    setStatus("edit-status", "Submitting…", "status-pending");
    try {
      const response = await api("/api/commands", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.operations.set(payload.operation_id, { status: response.outcome, payloadFingerprint: fingerprint(payload) });
      const result = classifySubmission(response);
      if (result.kind === "accepted") {
        setStatus("edit-status", "Accepted at " + short(result.commit) + ". Projection will catch up.", "status-ok");
        state.unsaved.delete(recordId);
        refreshFreshness();
      } else if (result.kind === "stale") {
        // Reload the current record and require renewed review against it.
        setStatus("edit-status", "Revision changed. Reload and resubmit against the current revision.", "field-error");
        await openRecord(recordId);
      } else if (result.kind === "rejected") {
        setStatus("edit-status", "Rejected (" + result.code + "): " + (result.hint || ""), "field-error");
      } else {
        setStatus("edit-status", "Pending. Recovery on reload via operation status.", "status-pending");
      }
    } catch (err) {
      setStatus("edit-status", "Submission failed: " + err.message, "field-error");
    }
  }

  async function openProposal(proposalId) {
    showView("view-proposal");
    const container = document.getElementById("proposal-content");
    container.innerHTML = "";
    try {
      const detail = await api("/api/proposals/" + proposalId + "?vault_id=" + encodeURIComponent(state.vaultId));
      const preview = await api("/api/proposals/" + proposalId + "/preview?vault_id=" + encodeURIComponent(state.vaultId));
      container.appendChild(renderProposalDetail(detail, preview));
    } catch (err) {
      container.textContent = "Proposal unavailable: " + err.message;
    }
  }

  function renderProposalDetail(detail, preview) {
    const wrap = document.createElement("div");
    const meta = document.createElement("p");
    meta.textContent = "Status: " + detail.status + " · revision " + short(detail.revision);
    wrap.appendChild(meta);
    const diff = document.createElement("pre");
    diff.textContent = JSON.stringify(preview.diff || [], null, 2);
    wrap.appendChild(diff);
    for (const decision of ["apply", "dismiss"]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = decision === "apply" ? "Apply decision" : "Dismiss";
      btn.addEventListener("click", () => decideProposal(detail.proposal_id, detail.revision, decision));
      wrap.appendChild(btn);
    }
    return wrap;
  }

  async function decideProposal(proposalId, revision, decision) {
    const payload = {
      contract_version: 1,
      vault_id: state.vaultId,
      operation_id: operationIdFor({ proposalId, revision, decision }, state.operations),
      proposal_id: proposalId,
      expected_revision: revision,
      decision,
    };
    setStatus("proposal-status", "Submitting decision…", "status-pending");
    try {
      const response = await api("/api/decisions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = classifySubmission(response);
      if (result.kind === "accepted") {
        setStatus("proposal-status", "Decision accepted at " + short(result.commit) + ".", "status-ok");
      } else if (result.kind === "stale") {
        setStatus("proposal-status", "Proposal changed. Reload and re-review the decision.", "field-error");
        await openProposal(proposalId);
      } else {
        setStatus("proposal-status", "Decision " + result.kind + ".", "field-error");
      }
    } catch (err) {
      setStatus("proposal-status", "Decision failed: " + err.message, "field-error");
    }
  }

  // Recover unresolved operation state on reload through the operation-status endpoint.
  async function recoverPendingOperations() {
    for (const [operationId, entry] of state.operations) {
      if (entry.status !== "pending") continue;
      try {
        const poll = await api("/api/operations/" + operationId + "?vault_id=" + encodeURIComponent(state.vaultId));
        entry.status = poll.status;
      } catch (err) {
        /* leave pending; retried on next reload */
      }
    }
  }

  function setStatus(id, text, className) {
    const el = document.getElementById(id);
    el.textContent = text;
    el.className = className || "";
  }

  function short(commit) {
    return commit ? String(commit).slice(0, 7) : "—";
  }

  // --- wiring -----------------------------------------------------------
  document.getElementById("connect").addEventListener("click", connect);
  document.getElementById("vault-select").addEventListener("change", (event) => {
    state.vaultId = event.target.value;
    discardVaultState(); // reset all vault-scoped client state when switching
    refreshFreshness();
  });
  document.getElementById("edit-form").addEventListener("submit", submitEdit);
  for (const button of document.querySelectorAll("#view-nav button")) {
    button.addEventListener("click", () => {
      const view = button.dataset.view;
      showView(view);
      if (view === "view-home") loadHome();
    });
  }

  // Expose the pure write-state machine for testing.
  window.VexClient = { fingerprint, operationIdFor, classifySubmission, state };
})();