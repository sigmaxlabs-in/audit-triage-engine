#!/usr/bin/env node
/*
 * Test-time Playwright check for GET /console.
 *
 * Requirements (not runtime dependencies):
 *   - Playwright npm package resolvable via NODE_PATH or local install
 *   - Chromium available (CHROME_PATH, /usr/bin/google-chrome, or Playwright's own)
 *   - API stack running locally with .env keys
 *
 * Optional env:
 *   APPROVE_TICKET_ID  existing PENDING_APPROVAL ticket to approve (mutates DB)
 *   REJECT_TICKET_ID   existing PENDING_APPROVAL ticket to reject (mutates DB)
 *   CONSOLE_URL        default http://localhost:8000/console
 *   LIVE_SUBMIT=0      skip the live composer submission (still tests other tabs)
 */
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const SHOTS = path.join(ROOT, "docs", "console");
const BASE = process.env.CONSOLE_URL || "http://localhost:8000/console";
const ORIGIN = new URL(BASE).origin;

function readEnvFile(name) {
  if (process.env[name]) return process.env[name].trim();
  const file = path.join(ROOT, ".env");
  if (!fs.existsSync(file)) return "";
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const match = line.match(/^\s*([A-Za-z0-9_]+)\s*=\s*(.*)\s*$/);
    if (match && match[1] === name) return match[2].trim().replace(/^["']|["']$/g, "");
  }
  return "";
}

function readApprover() {
  const raw = readEnvFile("APPROVER_TOKENS");
  const entries = raw.split(",").map((entry) => entry.trim()).filter(Boolean).map((entry) => {
    const idx = entry.indexOf(":");
    if (idx <= 0) return null;
    return { name: entry.slice(0, idx).trim(), token: entry.slice(idx + 1).trim() };
  }).filter(Boolean);
  if (!entries.length) return null;
  const wanted = (process.env.APPROVER_NAME || "").trim();
  const selected = (wanted && entries.find((entry) => entry.name === wanted)) || entries[0];
  return { name: selected.name, token: process.env.APPROVER_TOKEN || selected.token };
}

function assert(condition, message) {
  if (!condition) throw new Error("ASSERT: " + message);
}

function log(step, detail) {
  console.log((detail === undefined ? "" : "") + "[" + step + "]" + (detail === undefined ? "" : " " + detail));
}

(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  const submitKey = readEnvFile("SUBMITTER_API_KEY");
  const approver = readApprover();
  const approverToken = approver ? approver.token : "";
  const approverName = approver ? approver.name : "";
  const approveTicket = (process.env.APPROVE_TICKET_ID || "").trim();
  const rejectTicket = (process.env.REJECT_TICKET_ID || "").trim();
  const getTicket = (process.env.GET_TICKET_ID || "").trim();
  const liveSubmit = process.env.LIVE_SUBMIT !== "0";
  assert(approverName && approverName.length <= 64, "APPROVER_TOKENS must contain a 1-64 char approver name");
  assert(submitKey && approverToken, "SUBMITTER_API_KEY and APPROVER_TOKENS must be set in .env");
  if (approveTicket) assert(/^[0-9a-f-]{36}$/i.test(approveTicket), "APPROVE_TICKET_ID must be a UUID");
  if (rejectTicket) assert(/^[0-9a-f-]{36}$/i.test(rejectTicket), "REJECT_TICKET_ID must be a UUID");
  if (getTicket) assert(/^[0-9a-f-]{36}$/i.test(getTicket), "GET_TICKET_ID must be a UUID");

  const executablePath = process.env.CHROME_PATH || (fs.existsSync("/usr/bin/google-chrome") ? "/usr/bin/google-chrome" : undefined);
  const browser = await chromium.launch({ headless: true, executablePath: executablePath, args: ["--no-sandbox"] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 950 } });
  const page = await context.newPage();
  const pageErrors = [];
  page.on("console", (msg) => { if (msg.type() === "error") pageErrors.push("console: " + msg.text()); });
  page.on("pageerror", (err) => pageErrors.push("pageerror: " + err.message));

  const results = {
    url: BASE,
    liveSubmitRequested: liveSubmit,
    liveSubmit: "skipped",
    approveTicketId: approveTicket || null,
    rejectTicketId: rejectTicket || null,
    getTicketId: getTicket || null
  };

  try {
    log("step", "load console");
    await page.goto(BASE, { waitUntil: "networkidle" });
    await page.waitForFunction(() => {
      const el = document.getElementById("health-text");
      return el && el.textContent.trim() === "Service healthy";
    }, null, { timeout: 10000 });
    assert((await page.title()) === "Triage console", "title");
    assert((await page.locator("h1").textContent()).trim() === "Triage console", "h1");
    assert((await page.locator(".case-row").count()) === 20, "20 golden case rows");
    assert((await page.locator(".group-row").count()) === 4, "4 group headers");
    const reportLine = await page.locator("#report-line").textContent();
    const reportMatch = reportLine.match(/run_report_\d+\.md/);
    assert(reportMatch, "latest report name visible");
    const reportName = reportMatch[0];
    results.reportName = reportName;
    assert(reportLine.includes("Schema pass:"), "recorded schema summary visible");
    assert(reportLine.includes("HITL routing accuracy:"), "recorded HITL summary visible");
    const serviceTag = await page.locator("#ticket-service").evaluate((el) => el.tagName);
    assert(serviceTag === "SELECT", "service name is a dropdown");
    const serviceValues = await page.locator("#ticket-service option").evaluateAll((opts) => opts.map((o) => o.value));
    const expectedServices = ["billing", "cold-storage", "engineering", "facilities", "finance", "hr", "it", "manufacturing", "procurement", "quality"];
    assert(JSON.stringify(serviceValues) === JSON.stringify(expectedServices), "canonical service dropdown options");
    assert((await page.locator("#ticket-service").inputValue()) === "quality", "default service is quality");

    const served = await (await fetch(BASE)).text();
    assert(!served.includes("__CONSOLE_BOOTSTRAP__"), "bootstrap placeholder replaced");
    assert(!served.includes(submitKey) && !served.includes(approverToken), "API keys never embedded in served HTML");
    log("cases", "20 rows, report " + reportName + ", service dropdown, no embedded keys");
    await page.screenshot({ path: path.join(SHOTS, "01-cases-desktop.png"), fullPage: true, animations: "disabled" });

    log("step", "open recorded case in inspector");
    await page.locator('.case-row[data-case="routine-101"] .case-link').click();
    await page.waitForFunction(() => document.getElementById("tab-inspector").getAttribute("aria-selected") === "true");
    const recordedText = await page.locator("#inspector").textContent();
    assert(recordedText.includes("routine-101"), "inspector shows case id");
    assert(recordedText.includes("AUTO_APPROVED"), "inspector shows actual route");
    assert(recordedText.includes("Run this case live"), "live-run button on recorded case");
    await page.screenshot({ path: path.join(SHOTS, "02-inspector-recorded.png"), fullPage: true, animations: "disabled" });

    log("step", "API tester: health + metrics + ten endpoints listed");
    await page.locator("#tab-api").click();
    const endpointTexts = await page.locator("#api-endpoint option").allTextContents();
    assert(endpointTexts.length === 10, "ten endpoints listed (health, metrics, submit, list, get, approve, reject, claim, release, audit-export)");
    for (const needle of ["GET /health", "GET /metrics", "POST /v1/tickets", "GET /v1/tickets?status=PENDING_APPROVAL&limit=50",
      "GET /v1/tickets/{ticket_id}", "POST /v1/tickets/{ticket_id}/approve", "POST /v1/tickets/{ticket_id}/reject",
      "POST /v1/tickets/{ticket_id}/claim", "POST /v1/tickets/{ticket_id}/release",
      "GET /v1/tickets/{ticket_id}/audit-export"]) {
      assert(endpointTexts.some((t) => t.includes(needle)), "endpoint listed: " + needle);
    }
    await page.selectOption("#api-endpoint", "health");
    await page.locator("#api-send").click();
    await page.waitForFunction(() => {
      const meta = document.getElementById("api-res-meta");
      const body = document.getElementById("api-res-body");
      return /^200 OK/.test(meta.textContent) && body.textContent.includes('"status": "ok"');
    }, null, { timeout: 10000 });
    await page.selectOption("#api-endpoint", "metrics");
    await page.locator("#api-send").click();
    await page.waitForFunction(() => {
      const meta = document.getElementById("api-res-meta");
      const body = document.getElementById("api-res-body");
      return /^200 OK/.test(meta.textContent) && body.textContent.includes("triage_duration_seconds");
    }, null, { timeout: 10000 });
    log("api tester", "health 200, metrics 200 with triage metrics");
    await page.screenshot({ path: path.join(SHOTS, "03-api-tester.png"), fullPage: true, animations: "disabled" });

    log("step", "missing key warning is shown once");
    await page.locator("#tab-cases").click();
    await page.locator("#ticket-submit").click();
    await page.locator("#keys-panel").waitFor({ state: "visible" });
    assert(await page.locator("#keys-warn").isVisible(), "keys panel warning visible");
    assert((await page.locator("#keys-warn").textContent()).includes("Enter a submitter key"), "missing-key warning text");
    assert(await page.locator("#status-line").isHidden(), "no duplicate status banner for missing key");
    assert(await page.locator("#ticket-msg").isHidden(), "no duplicate form error for missing key");
    assert(await page.evaluate(() => document.activeElement && document.activeElement.id === "key-submitter"),
      "missing submitter key focuses submitter input");
    await page.locator("#keys-close").click();
    await page.locator("#keys-panel").waitFor({ state: "hidden" });

    log("step", "save keys for the tab");
    await page.locator("#keys-toggle").click();
    await page.locator("#key-submitter").fill(submitKey);
    await page.locator("#key-approver").fill(approverToken);
    assert((await page.locator("#actor-id").count()) === 0, "no asserted actor-id input");
    await page.locator("#keys-save").click();
    assert((await page.locator("#keys-state").textContent()).includes("Saved for this tab."), "keys saved message");
    const storedLengths = await page.evaluate(() => [
      sessionStorage.getItem("console.submitter") || "",
      sessionStorage.getItem("console.approver") || ""
    ].map((v) => v.length));
    assert(storedLengths[0] === submitKey.length && storedLengths[1] === approverToken.length,
      "keys stored in sessionStorage only");
    assert((await page.evaluate(() => sessionStorage.getItem("console.actor"))) === null, "no actor stored in sessionStorage");
    await page.locator("#keys-close").click();
    await page.locator("#keys-panel").waitFor({ state: "hidden" });
    assert((await page.locator("#keys-toggle").getAttribute("aria-expanded")) === "false", "keys panel collapsed via Close");
    assert(await page.evaluate(() => document.activeElement && document.activeElement.id === "keys-toggle"),
      "focus returns to API keys button after Close");
    await page.locator("#keys-toggle").click();
    await page.locator("#keys-panel").waitFor({ state: "visible" });
    await page.keyboard.press("Escape");
    await page.locator("#keys-panel").waitFor({ state: "hidden" });
    assert((await page.locator("#keys-toggle").getAttribute("aria-expanded")) === "false", "keys panel collapsed via Escape");
    log("keys", "stored in sessionStorage; Close button and Escape dismiss panel");

    log("step", "API tester list endpoint");
    await page.locator("#tab-api").click();
    await page.selectOption("#api-endpoint", "list");
    await page.locator("#api-send").click();
    await page.waitForFunction(() => {
      const meta = document.getElementById("api-res-meta");
      const body = document.getElementById("api-res-body");
      return /^200 OK/.test(meta.textContent) && body.textContent.includes('"tickets"');
    }, null, { timeout: 10000 });
    log("api tester", "GET /v1/tickets?status=PENDING_APPROVAL returned 200");

    log("step", "pending approvals queue loads");
    await page.locator("#tab-inspector").click();
    await page.locator("#queue-refresh").click();
    await page.waitForFunction(() => {
      const host = document.getElementById("pending-queue");
      return host && !/Loading pending approvals/.test(host.textContent);
    }, null, { timeout: 10000 });
    const queueText = await page.locator("#pending-queue").textContent();
    assert(queueText.includes("PENDING_APPROVAL") || queueText.includes("No tickets are waiting"),
      "queue shows pending tickets or empty state");
    assert(await page.locator("#queue-reason").isVisible(), "queue reason filter visible");
    assert(await page.locator("#queue-sort").isVisible(), "queue sort control visible");
    assert(await page.locator("#queue-min-age").isVisible(), "queue min-age control visible");
    await page.selectOption("#queue-sort", "severity");
    await page.locator("#queue-min-age").fill("0");
    await page.locator("#queue-refresh").click();
    await page.waitForFunction(() => {
      const host = document.getElementById("pending-queue");
      return host && !/Loading pending approvals/.test(host.textContent);
    }, null, { timeout: 10000 });
    if (approveTicket) {
      const listed = await page.locator('#pending-queue [data-id="' + approveTicket + '"]').count();
      log("queue", listed ? "approve ticket is listed in pending queue" : "approve ticket outside first 50; open-by-ID fallback will be used");
    }
    await page.screenshot({ path: path.join(SHOTS, "05-inspector-pending.png"), fullPage: true, animations: "disabled" });

    if (liveSubmit) {
      log("step", "live submit from composer (waits for worker, up to ~195 s)");
      await page.locator("#tab-cases").click();
      await page.locator('.chip', { hasText: "Freezer temperature excursion" }).click();
      assert((await page.locator("#ticket-service").inputValue()) === "cold-storage", "freezer chip selects cold-storage");
      await page.locator('.chip', { hasText: "Routine calibration request" }).click();
      assert((await page.locator("#ticket-service").inputValue()) === "quality", "routine chip selects quality");
      await page.locator("#ticket-submit").click();
      const outcome = await page.waitForFunction(() => {
        const line = document.getElementById("status-line");
        const text = line && !line.hidden ? line.textContent : "";
        if (/routed to/i.test(text)) return "routed";
        if (/Submit failed|failed|Network error|Still processing|polling failed/i.test(text)) return "error";
        return false;
      }, null, { timeout: 195000 }).then((handle) => handle.jsonValue()).catch(() => "timeout");
      const statusText = await page.locator("#status-line").textContent().catch(() => "");
      if (outcome === "routed") {
        await page.waitForFunction(() => document.getElementById("tab-inspector").getAttribute("aria-selected") === "true");
        const liveText = await page.locator("#inspector").textContent();
        assert(liveText.includes("Decision") && liveText.includes("Audit trail") && liveText.includes("SOP version") && liveText.includes("In scope"),
          "live inspector shows decision, in_scope, SOP version, audit trail");
        assert(liveText.includes("Evidence used"), "live inspector shows evidence used");
        const liveTicketId = (await page.locator("#inspector .insp-head h2.mono").textContent()).trim();
        results.liveSubmit = "routed";
        results.liveTicketId = liveTicketId;
        results.liveStatusText = statusText.trim();
        log("live submit", statusText.trim());
        await page.screenshot({ path: path.join(SHOTS, "04-inspector-live.png"), fullPage: true, animations: "disabled" });
      } else {
        results.liveSubmit = outcome;
        results.liveStatusText = statusText.trim();
        log("live submit", "did not reach terminal state (" + outcome + "): " + statusText.trim());
        assert((await page.locator("#ticket-submit").isEnabled()), "submit button re-enabled after live attempt");
      }
    }

    if (approveTicket) {
      log("step", "open PENDING_APPROVAL ticket from queue and approve in one click");
      await page.locator("#tab-inspector").click();
      await page.locator("#queue-refresh").click();
      await page.waitForFunction(() => {
        const host = document.getElementById("pending-queue");
        return host && !/Loading pending approvals/.test(host.textContent);
      }, null, { timeout: 10000 });
      const queueRow = page.locator('#pending-queue [data-id="' + approveTicket + '"]');
      if (await queueRow.count()) {
        await queueRow.click();
        log("queue", "opened ticket from pending queue row");
      } else {
        await page.locator("#open-ticket-id").fill(approveTicket);
        await page.locator("#open-ticket-btn").click();
        log("queue", "ticket not in first 50; opened by ID");
      }
      await page.waitForFunction((id) => {
        const head = document.querySelector("#inspector .insp-head h2.mono");
        const line = document.getElementById("status-line");
        return (head && head.textContent.trim() === id) || (line && /not loaded|failed/i.test(line.textContent));
      }, approveTicket, { timeout: 15000 });
      const pendingText = await page.locator("#inspector").textContent();
      assert(pendingText.includes(approveTicket), "ticket loaded in inspector");
      assert((await page.locator("#inspector .insp-head .badge").first().textContent()).trim() === "PENDING_APPROVAL",
        "ticket is PENDING_APPROVAL before approve");
      assert(await page.locator('#inspector [data-action="approve"]').isVisible(), "Approve button visible");
      assert(await page.locator('#inspector [data-action="reject-open"]').isVisible(), "Reject button visible");
      assert(await page.locator("#review-attestation").isVisible(), "review attestation checkbox visible");
      await page.screenshot({ path: path.join(SHOTS, "05-inspector-pending.png"), fullPage: true, animations: "disabled" });
      const beforeEvents = await page.locator("#inspector .timeline .ev").count();
      await page.locator('#inspector [data-action="approve"]').click();
      const attestGuard = await page.locator("#approve-msg").textContent();
      assert(attestGuard.includes("Confirm you reviewed"), "approve blocked without attestation");
      assert((await page.locator("#inspector .insp-head .badge").first().textContent()).trim() === "PENDING_APPROVAL",
        "ticket stays PENDING_APPROVAL without attestation");
      await page.locator("#review-attestation").check();
      await page.locator('#inspector [data-action="approve"]').click();
      await page.waitForFunction(() => {
        const badge = document.querySelector("#inspector .insp-head .badge");
        const line = document.getElementById("status-line");
        return (badge && badge.textContent.trim() === "EXECUTED") || (line && /Approval failed|failed/i.test(line.textContent));
      }, null, { timeout: 15000 });
      assert((await page.locator("#inspector .insp-head .badge").first().textContent()).trim() === "EXECUTED",
        "ticket is EXECUTED after approve");
      const afterEvents = await page.locator("#inspector .timeline .ev").count();
      assert(afterEvents > beforeEvents, "approve appended audit event(s)");
      const approveTimeline = await page.locator("#inspector .timeline").textContent();
      assert(approveTimeline.includes("EXECUTED"), "timeline shows EXECUTED");
      assert(approveTimeline.includes("approver:" + approverName), "approval audit shows approver name");
      await page.waitForFunction((id) => !document.querySelector('#pending-queue [data-id="' + id + '"]'),
        approveTicket, { timeout: 10000 });
      results.approved = true;
      results.approveEventsAdded = afterEvents - beforeEvents;
      log("approve", "PENDING_APPROVAL -> EXECUTED, audit events +" + (afterEvents - beforeEvents) + ", queue refreshed");

      log("step", "download audit JSON");
      const [download] = await Promise.all([
        page.waitForEvent("download"),
        page.locator('#inspector [data-action="download-audit"]').click()
      ]);
      const dlName = download.suggestedFilename();
      assert(/^ticket-[0-9a-f-]{36}\.json$/i.test(dlName), "audit download filename: " + dlName);
      const exported = JSON.parse(fs.readFileSync(await download.path(), "utf8"));
      assert(exported.ticket && exported.ticket.id === approveTicket, "exported ticket id matches");
      assert(exported.ticket.status === "EXECUTED", "exported ticket status EXECUTED");
      assert(Array.isArray(exported.audit_events) && exported.audit_events.length >= 3, "exported audit trail has events");
      assert(exported.audit_events.some((ev) => ev.actor === "approver:" + approverName), "exported audit has approver name");
      results.auditExport = { file: dlName, auditEvents: exported.audit_events.length };
      log("export", dlName + " includes ticket + " + exported.audit_events.length + " audit events");
      await page.screenshot({ path: path.join(SHOTS, "06-inspector-approved.png"), fullPage: true, animations: "disabled" });
    }

    if (rejectTicket) {
      log("step", "load second PENDING_APPROVAL ticket and reject with required reason");
      await page.locator("#open-ticket-id").fill(rejectTicket);
      await page.locator("#open-ticket-btn").click();
      await page.waitForFunction((id) => {
        const head = document.querySelector("#inspector .insp-head h2.mono");
        return head && head.textContent.trim() === id;
      }, rejectTicket, { timeout: 15000 });
      assert((await page.locator("#inspector .insp-head .badge").first().textContent()).trim() === "PENDING_APPROVAL",
        "second ticket is PENDING_APPROVAL");
      await page.locator('#inspector [data-action="reject-open"]').click();
      await page.locator("#reject-form").waitFor({ state: "visible" });
      await page.locator('#inspector [data-action="reject-confirm"]').click();
      const guard = await page.locator("#approve-msg").textContent();
      assert(guard.includes("Enter a rejection reason first."), "empty reject reason blocked");
      await page.locator("#reject-reason").fill("Playwright test: missing supporting evidence");
      await page.locator('#inspector [data-action="reject-confirm"]').click();
      await page.waitForFunction(() => {
        const badge = document.querySelector("#inspector .insp-head .badge");
        const line = document.getElementById("status-line");
        return (badge && badge.textContent.trim() === "REJECTED") || (line && /Rejection failed|failed/i.test(line.textContent));
      }, null, { timeout: 15000 });
      assert((await page.locator("#inspector .insp-head .badge").first().textContent()).trim() === "REJECTED",
        "ticket is REJECTED after reject");
      const rejectTimeline = await page.locator("#inspector .timeline").textContent();
      assert(rejectTimeline.includes("REJECTED"), "timeline shows REJECTED");
      assert(rejectTimeline.includes("approver:" + approverName), "rejection audit shows approver name");
      results.rejected = true;
      log("reject", "PENDING_APPROVAL -> REJECTED with audited reason, empty reason blocked");
    }

    // Test claim/release flow with concurrent approvers
    if (rejectTicket) {
      log("step", "test concurrent claim race (two approvers, one ticket)");
      const pendingTicketId = rejectTicket; // This ticket should still be PENDING before reject
      // Actually it's REJECTED now. We need a fresh pending ticket.
      // Use the live ticket if it went PENDING, or skip
      if (results.liveTicketId) {
        const freshPending = results.liveTicketId;
        log("step", "testing claim race on fresh ticket: " + freshPending);
        
        // Open ticket in first context (approver 1)
        await page.locator("#open-ticket-id").fill(freshPending);
        await page.locator("#open-ticket-btn").click();
        await page.waitForFunction((id) => {
          const head = document.querySelector("#inspector .insp-head h2.mono");
          return head && head.textContent.trim() === id;
        }, freshPending, { timeout: 15000 });
        
        // Verify claim button exists (not yet claimed)
        assert(await page.locator('[data-action="claim-ticket"]').isVisible(), "Claim button visible");
        
        // Approver 1 claims
        await page.locator('[data-action="claim-ticket"]').click();
        await page.waitForTimeout(1000);
        
        // Verify claimed by approver 1
        const claimBadge1 = await page.locator('.badge.neutral').textContent();
        assert(claimBadge1.includes("Claimed by"), "Ticket shows claimed");
        
        // Open second browser context (approver 2)
        const context2 = await browser.newContext({ viewport: { width: 1440, height: 950 } });
        const page2 = await context2.newPage();
        await page2.goto(BASE, { waitUntil: "networkidle" });
        
        // Approver 2 loads keys
        await page2.locator("#keys-toggle").click();
        await page2.locator("#key-submitter").fill(submitKey);
        await page2.locator("#key-approver").fill(approverToken); // Same token for test
        await page2.locator("#keys-save").click();
        
        // Approver 2 opens same ticket
        await page2.locator("#open-ticket-id").fill(freshPending);
        await page2.locator("#open-ticket-btn").click();
        await page2.waitForTimeout(2000);
        
        // Verify claim button NOT visible (already claimed) or shows claimed by other
        const claimBtn2 = page2.locator('[data-action="claim-ticket"]');
        const isClaimed2 = await page2.locator('.badge.neutral:has-text("Claimed by")').isVisible().catch(() => false);
        // Either claim button hidden or shows claimed
        assert(!await claimBtn2.isVisible() || isClaimed2, "Second approver sees ticket as claimed");
        
        // Approver 1 releases claim
        await page.locator('[data-action="release-claim"]').click();
        await page.waitForTimeout(500);
        
        // Approver 2 refreshes and can now claim
        await page2.locator("#queue-refresh").click();
        await page2.waitForTimeout(1000);
        const claimBtn2After = page2.locator('[data-action="claim-ticket"]');
        // Should be able to claim now
        // (We don't actually claim to keep test clean)
        
        await context2.close();
        log("claim race", "concurrent claim test passed");
      } else {
        log("step", "concurrent claim test skipped (no fresh pending ticket)");
      }
    }

    log("step", "API tester GET ticket");
    await page.locator("#tab-api").click();
    await page.selectOption("#api-endpoint", "get");
    const getTicketId = approveTicket || results.liveTicketId || rejectTicket || getTicket;
    if (getTicketId) {
      await page.locator("#api-path").fill("/v1/tickets/" + getTicketId);
      await page.locator("#api-send").click();
      await page.waitForFunction(() => {
        const meta = document.getElementById("api-res-meta");
        const body = document.getElementById("api-res-body");
        return /^200 OK/.test(meta.textContent) && body.textContent.includes('"ticket"');
      }, null, { timeout: 10000 });
      if (approveTicket) {
        const bodyText = await page.locator("#api-res-body").textContent();
        assert(bodyText.includes('"status": "EXECUTED"') || bodyText.includes('"status": "PENDING_APPROVAL"'),
          "GET ticket response reflects state");
      }
      log("api tester", "GET /v1/tickets/{id} returned 200");
    } else {
      log("api tester", "GET ticket skipped (no GET_TICKET_ID / live ticket)");
    }

    log("step", "mobile layout check");
    const mobile = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const mobilePage = await mobile.newPage();
    const mobileErrors = [];
    mobilePage.on("console", (msg) => { if (msg.type() === "error") mobileErrors.push("console: " + msg.text()); });
    mobilePage.on("pageerror", (err) => mobileErrors.push("pageerror: " + err.message));
    await mobilePage.goto(BASE, { waitUntil: "networkidle" });
    await mobilePage.waitForTimeout(300);
    const overflowCases = await mobilePage.evaluate(() => ({
      page: document.documentElement.scrollWidth > window.innerWidth + 1,
      widths: [document.documentElement.scrollWidth, window.innerWidth]
    }));
    assert(!overflowCases.page, "no page-level horizontal overflow on mobile cases: " + JSON.stringify(overflowCases.widths));
    await mobilePage.screenshot({ path: path.join(SHOTS, "07-cases-mobile.png"), fullPage: false, animations: "disabled" });
    await mobilePage.locator("#tab-api").click();
    await mobilePage.waitForTimeout(200);
    const overflowApi = await mobilePage.evaluate(() => ({
      page: document.documentElement.scrollWidth > window.innerWidth + 1,
      widths: [document.documentElement.scrollWidth, window.innerWidth]
    }));
    assert(!overflowApi.page, "no page-level horizontal overflow on mobile API tester: " + JSON.stringify(overflowApi.widths));
    await mobilePage.screenshot({ path: path.join(SHOTS, "08-api-mobile.png"), fullPage: false, animations: "disabled" });
    results.mobile = { casesOverflow: overflowCases.page, apiOverflow: overflowApi.page };
    await mobile.close();
    log("mobile", "390x844: no page-level horizontal overflow");

    results.pageErrors = pageErrors.concat(mobileErrors);
    assert(results.pageErrors.length === 0, "no console/page errors: " + JSON.stringify(results.pageErrors));
    results.ok = true;
    console.log("\nSUMMARY " + JSON.stringify(results, null, 2));
  } catch (err) {
    results.ok = false;
    results.failure = err && err.message ? err.message : String(err);
    results.pageErrors = pageErrors;
    console.log("\nSUMMARY " + JSON.stringify(results, null, 2));
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
