// Run from frontend after npm run build, with Playwright Chromium available.
// Serve only built assets from disk. All API traffic and SSE are intercepted.
import assert from "node:assert/strict";
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";

const output = ".taste-skill/workspaces";
mkdirSync(output, { recursive: true });

const managed = {
  id: 1, slug: "bay-dental", business_name: "Bay Dental Clinic", industry: "Healthcare",
  billing_mode: "managed", status: "pending_setup", requested_channels: 4,
  max_concurrent_calls: 2, monthly_minute_cap: 1200, minutes_used_this_month: 0,
  managed_did_number: null, notes: "",
};
const byo = {
  ...managed, id: 2, slug: "grove", business_name: "Grove Studio", industry: "Design",
  billing_mode: "byo_frejun", status: "active", minutes_used_this_month: 184,
};
const members = [
  { id: 1, full_name: "Workspace owner", email: "owner@example.test", role: "owner", is_active: true },
  { id: 2, full_name: "Front desk", email: "reception@example.test", role: "agent", is_active: true },
  { id: 3, full_name: "Weekend support", email: "weekend@example.test", role: "agent", is_active: false },
];
function mockApi(tenant) {
  const root = "https://voice.example.test/api/v1/teler" + (tenant === byo ? "/t/grove" : "");
  return {
    me: { ...members[0], tenant, is_superadmin: true },
    tenants: [managed, byo], team: members,
    telephony: {
      ...tenant, active_channels: 0, flow_url: root + "/flow", webhooks_url: root + "/webhooks",
      byo_teler_from_number: "", sip_uri: "", sip_domain: "", sip_handoff_uri: "", sip_username: "",
      byo_teler_api_key_configured: true, byo_teler_webhook_secret_configured: true,
      teler_mode: "voice_app", sip_auth_mode: "ip_acl", sip_transport: "tls",
    },
    summary: {
      active_playbook_slug: "desk", active_calls: 0, total_calls: 0, appointments_booked: 0,
      appointments_rescheduled: 0, missed_leads_total: 0, leads_recovered: 0, recovery_rate_pct: 0,
      estimated_recovered_revenue: 0, currency: "INR", avg_ticket_value: 1200,
    },
    playbooks: [{ slug: "desk", name: "Reception", is_active: true, language_code: "en-US", voice_name: "Aoede" }],
  };
}

const browser = await chromium.launch();
try {
  for (const width of [390, 768, 1440]) {
    const page = await browser.newPage({
      viewport: { width, height: width === 390 ? 844 : width === 768 ? 1024 : 900 },
      reducedMotion: "reduce", serviceWorkers: "block",
    });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.setDefaultTimeout(10000);
    await page.addInitScript(() => {
      window.EventSource = class extends EventTarget {
        constructor() { super(); setTimeout(() => this.dispatchEvent(new Event("ready")), 20); }
        close() {}
      };
    });
    let tenant;
    await page.route("**/*", (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/") return route.fulfill({ path: ".next/server/app/index.html" });
      if (/^\/_next\/static\/[\w./-]+$/.test(path) && !path.includes("..")) {
        return route.fulfill({ path: path.replace("/_next/", ".next/") });
      }
      if (path.startsWith("/api/v1/")) {
        if (!tenant) return route.fulfill({ status: 401, json: {} });
        const data = mockApi(tenant);
        return route.fulfill({ json: data[path.split("/").at(-1)] ?? [] });
      }
      return route.abort();
    });
    async function capture(name, ready) {
      await ready.waitFor();
      await page.evaluate(() => document.fonts.ready);
      await page.evaluate(() => window.scrollTo(0, 0));
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, name);
      assert.deepEqual(errors, []);
      await page.screenshot({ path: output + "/" + name + "-" + width + ".png", fullPage: true, animations: "disabled" });
    }
    async function open(label) {
      await page.getByRole("navigation", { name: width < 768 ? "Mobile navigation" : "Primary navigation" })
        .getByRole("button", { name: label }).click();
    }

    await page.goto("https://console.example.test/");
    await page.getByRole("button", { name: "Create Business Account" }).click();
    await page.getByRole("radio", { name: /BYO-FreJun/ }).check();
    await capture("signup", page.getByRole("checkbox"));
    tenant = managed;
    await page.reload();
    await capture("pending", page.getByText("No calls recorded yet"));
    assert.equal(await page.getByRole("button", { name: "Dial", exact: true }).isDisabled(), true);
    await open(/Phone|Telephony/);
    await capture("managed", page.getByText("Pending allocation"));
    await open(/Admin/);
    await capture("admin", page.getByText("Inspect workspace"));
    tenant = byo;
    await page.reload();
    await open("Team");
    await capture("team", page.getByText("Front desk"));
    await open(/Phone|Telephony/);
    await page.getByLabel("Elastic SIP Trunking").check();
    await capture("sip", page.getByText(/t\/grove\/flow/));

    // A fake clipboard keeps the operator's own clipboard untouched.
    await page.evaluate(() => {
      Object.defineProperty(navigator, "clipboard", {
        value: { writeText: async (value) => { window.copied = value; } },
      });
    });
    await page.getByRole("button", { name: "Copy Incoming Call URL" }).click();
    assert.equal(await page.evaluate(() => window.copied), "https://voice.example.test/api/v1/teler/t/grove/flow");
    const changes = [];
    await page.route("**/ops/telephony", (route) => {
      if (route.request().method() !== "PUT") return route.fallback();
      changes.push(route.request().postDataJSON());
      return route.fulfill({ json: mockApi(byo).telephony });
    });
    await page.getByLabel("SIP domain", { exact: true }).fill("pbx.example.test");
    await page.getByLabel("SIP handoff URI").fill("sip:desk@pbx.example.test");
    await page.getByRole("button", { name: "Clear Webhook secret" }).click();
    await page.getByRole("button", { name: "Save telephony" }).click();
    await page.getByText("Telephony settings saved.").waitFor();
    assert.deepEqual(changes, [{
      sip_domain: "pbx.example.test", sip_handoff_uri: "sip:desk@pbx.example.test",
      teler_mode: "sip_trunk", byo_teler_webhook_secret: "",
    }]);

    await open(/Admin/);
    await page.getByRole("button", { name: "Inspect workspace" }).waitFor();
    await page.route("**/admin/tenants/bay-dental/telephony", (route) =>
      route.fulfill({ status: 409, json: { detail: "Number already assigned." } }));
    await page.getByLabel("Managed DID number").fill("+12025550199");
    await page.getByRole("button", { name: "Save workspace" }).click();
    await page.getByText("Number already assigned.").waitFor();
    assert.equal(await page.getByLabel("Managed DID number").inputValue(), "+12025550199");
    assert.deepEqual(errors, []);
    console.log("Mock clipboard, SIP save, blank preservation and duplicate DID retry verified at " + width);
    await page.close();
    console.log(width + "px · 6 screenshots, no page errors or horizontal overflow");
  }
} finally {
  await browser.close();
}
