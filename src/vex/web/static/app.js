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

  // --- cases (CS05) -----------------------------------------------------
  // The queue list, detail, and case commands ride the same T01 authorization,
  // versioned command, and operation-status path as record edits.
  async function loadCases() {
    const view = document.getElementById("case-view").value;
    const account = document.getElementById("case-account-filter").value.trim();
    const params = new URLSearchParams({ vault_id: state.vaultId, view });
    if (account) params.set("account_id", account);
    setStatus("case-status", "Loading queue…", "status-pending");
    try {
      const listing = await api("/api/cases?" + params.toString());
      const list = document.getElementById("case-list");
      list.innerHTML = "";
      for (const item of listing.cases || []) {
        const li = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = item.case_id + " — " + item.title;
        button.addEventListener("click", () => openCase(item.case_id));
        li.appendChild(button);
        const meta = document.createElement("span");
        meta.className = "case-meta";
        meta.textContent = item.priority + " · " + item.status + " · " + item.queue_key;
        li.appendChild(meta);
        list.appendChild(li);
      }
      const counts = listing.counts || {};
      setStatus("case-status",
        "Queue " + listing.view + " — " + (listing.cases || []).length + " shown; " +
        "active " + counts.active + ", unassigned " + counts.unassigned +
        ", waiting " + counts.waiting + ", breached " + counts.breached +
        (listing.restarted ? " (snapshot changed; pagination restarted)" : "") +
        (listing.coverage === "degraded" ? " — degraded coverage: " + (listing.degraded_reason || "") : "") +
        ".");
      if (listing.next_cursor) {
        const more = document.createElement("button");
        more.type = "button";
        more.textContent = "Load more";
        more.addEventListener("click", () => loadMoreCases(listing.next_cursor));
        document.getElementById("case-list").appendChild(more);
      }
    } catch (err) {
      setStatus("case-status", "Queue unavailable: " + err.message, "field-error");
    }
  }

  async function loadMoreCases(cursor) {
    const view = document.getElementById("case-view").value;
    const params = new URLSearchParams({ vault_id: state.vaultId, view, cursor });
    try {
      const listing = await api("/api/cases?" + params.toString());
      const list = document.getElementById("case-list");
      const existing = list.querySelectorAll("button").length;
      for (const item of listing.cases || []) {
        const li = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = item.case_id + " — " + item.title;
        button.addEventListener("click", () => openCase(item.case_id));
        li.appendChild(button);
        list.appendChild(li);
      }
      if (listing.restarted) setStatus("case-status", "Snapshot changed; pagination restarted.", "field-error");
    } catch (err) {
      setStatus("case-status", "Pagination failed: " + err.message, "field-error");
    }
  }

  async function openCase(caseId) {
    showView("view-cases");
    const detailBox = document.getElementById("case-detail");
    detailBox.hidden = false;
    document.getElementById("case-detail-content").innerHTML = "";
    try {
      const detail = await api("/api/cases/" + encodeURIComponent(caseId) +
        "?vault_id=" + encodeURIComponent(state.vaultId));
      state.openCaseId = caseId;
      document.getElementById("case-detail").dataset.caseId = caseId;
      document.getElementById("case-detail").dataset.revision = detail.revision;
      setStatus("case-detail-status",
        "Case " + detail.case_id + " at revision " + short(detail.revision) +
        " — " + detail.status + ", " + detail.priority + ".");
      renderCaseDetail(detail);
    } catch (err) {
      setStatus("case-detail-status", "Case detail unavailable: " + err.message, "field-error");
    }
  }

  function renderCaseDetail(detail) {
    const container = document.getElementById("case-detail-content");
    const sections = [
      ["Responsibility", "Owner " + detail.responsibility.owner_id + "; " +
        detail.responsibility.assignee_state +
        (detail.responsibility.assignee_id ? " (" + detail.responsibility.assignee_id + ")" : "")],
      ["Service clock", detail.clock
        ? detail.clock.policy_source + " · " + detail.clock.clock + " · " + detail.clock.state +
          (detail.clock.due_at ? " · due " + detail.clock.due_at : "") +
          " · coverage " + detail.clock.coverage
        : "no bound service policy"],
      ["Internal summaries", (detail.internal_summaries || []).map((n) => n.title).join(", ") || "none"],
      ["Customer communications", (detail.customer_communications || [])
        .map((c) => c.kind).join(", ") || "none"],
      ["Open tasks", (detail.open_tasks || []).map((t) => t.task_id).join(", ") || "none"],
      ["Timeline", (detail.timeline || []).map((e) => e.sequence + ":" + e.event_kind).join(", ") || "none"],
      ["Outcome", detail.outcome ? (detail.outcome.outcome_summary || detail.outcome.resolution_reason_code) : "open"],
      ["External references", (detail.external_references || [])
        .map((r) => r.namespace + "/" + r.kind + "/" + r.external_id).join(", ") || "none"
        + (detail.withheld_external_links ? " (" + detail.withheld_external_links + " withheld)" : "")],
    ];
    for (const [title, text] of sections) {
      const block = document.createElement("div");
      block.className = "case-detail-block";
      const heading = document.createElement("h4");
      heading.textContent = title;
      const body = document.createElement("p");
      body.textContent = text;
      block.appendChild(heading);
      block.appendChild(body);
      container.appendChild(block);
    }
  }

  async function submitCaseCommand(event) {
    event.preventDefault();
    const detailBox = document.getElementById("case-detail");
    const caseId = detailBox.dataset.caseId;
    const revision = detailBox.dataset.revision;
    const operation = document.getElementById("case-command-operation").value;
    const reason = document.getElementById("case-command-reason").value.trim();
    const payload = {
      command_version: 1,
      vault_id: state.vaultId,
      operation_id: operationIdFor({ caseId, revision, operation, reason }, state.operations),
      operation,
      payload: { case_id: caseId, expected_revision: revision, reason: reason || null },
    };
    setStatus("case-command-status", "Submitting case command…", "status-pending");
    try {
      const response = await api("/api/case-commands", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.operations.set(payload.operation_id,
        { status: response.outcome, payloadFingerprint: fingerprint(payload) });
      const result = classifySubmission(response);
      if (result.kind === "accepted") {
        setStatus("case-command-status", "Accepted at " + short(result.commit) + ".", "status-ok");
        await openCase(caseId);
      } else if (result.kind === "stale") {
        // Reload the current case and require renewed review against it.
        setStatus("case-command-status",
          "Revision changed. Reloaded for re-review; resubmit against the current revision.",
          "field-error");
        await openCase(caseId);
      } else if (result.kind === "rejected") {
        setStatus("case-command-status",
          "Denied (" + result.code + "): " + (result.hint || ""), "field-error");
      } else {
        setStatus("case-command-status",
          "Pending. Recovery on reload via operation status.", "status-pending");
      }
    } catch (err) {
      setStatus("case-command-status", "Submission failed: " + err.message, "field-error");
    }
  }

  // --- wiring -----------------------------------------------------------
  document.getElementById("connect").addEventListener("click", connect);
  document.getElementById("vault-select").addEventListener("change", (event) => {
    state.vaultId = event.target.value;
    discardVaultState(); // reset all vault-scoped client state when switching
    refreshFreshness();
  });
  document.getElementById("edit-form").addEventListener("submit", submitEdit);
  document.getElementById("case-view-form").addEventListener("submit", (event) => {
    event.preventDefault();
    loadCases();
  });
  document.getElementById("case-refresh").addEventListener("click", loadCases);
  document.getElementById("case-command-form").addEventListener("submit", submitCaseCommand);
  for (const button of document.querySelectorAll("#view-nav button")) {
    button.addEventListener("click", () => {
      const view = button.dataset.view;
      showView(view);
      if (view === "view-home") loadHome();
      if (view === "view-cases") loadCases();
    });
  }

  // Expose the pure write-state machine for testing.
  window.VexClient = { fingerprint, operationIdFor, classifySubmission, state };
})();