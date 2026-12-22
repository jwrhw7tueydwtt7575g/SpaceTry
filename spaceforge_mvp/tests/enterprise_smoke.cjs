// Starts a fresh SQLite sandbox. Never points at an existing account or payment provider.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const { chromium } = require("playwright");
fs.mkdirSync("runs", { recursive: true });
const folder = fs.mkdtempSync(path.resolve("runs/enterprise-smoke-"));
const env = {
  ...process.env,
  SPACEFORGE_ENTERPRISE: "1",
  ENTERPRISE_DIR: folder + "/objects",
  SPACEFORGE_CLOUD: "0",
  DATABASE_URL: "sqlite:///" + folder + "/db",
  MISSION_RUNS_DIR: folder + "/runs",
  MAIL_OUTBOX: folder + "/mail",
  PAYMENT_MODE: "sandbox",
  SANDBOX_WEBHOOK_SECRET: randomBytes(32).toString("hex"),
  MISSION_TRAIN_PACE: "0",
  PUBLIC_ORIGIN: "",
};
const server = spawn(
  "python3",
  ["-m", "spaceforge_mvp.web.server", "--port", "18183"],
  { env, stdio: "inherit" },
);
const url = "http://127.0.0.1:18183";
const errors = [];
const desktop = { width: 1440, height: 900 },
  mobile = { width: 390, height: 844 };
async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ["--enable-unsafe-swiftshader"],
  });
  const click = (p, name) =>
    p.getByRole("button", { name, exact: true }).click();
  const fill = (p, label, text) =>
    p.getByLabel(label, { exact: true }).first().fill(text);
  const wait = (p, text) =>
    p.getByText(text, { exact: false }).first().waitFor();
  async function account(name) {
    const p = await browser.newPage({ viewport: desktop });
    p.setDefaultTimeout(15000);
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    const data = {
      email: name + "@example.test",
      password: randomBytes(16).toString("hex"),
    };
    const post = async (route, data) =>
      assert.ok(
        (await p.request.post(url + "/api/auth/" + route, { data })).ok(),
      );
    await post("register", data);
    const mail = fs
      .readdirSync(env.MAIL_OUTBOX)
      .map((f) => JSON.parse(fs.readFileSync(path.join(env.MAIL_OUTBOX, f))))
      .find((m) => m.email === data.email);
    await post("verify", { token: mail.token });
    await post("login", data);
    await p.goto(url);
    await p.locator("#workspaceLink").click();
    return p;
  }
  try {
    console.log("Evidence", folder);
    for (let i = 0; i < 80; i++) {
      if (
        await fetch(url + "/ready")
          .then((r) => r.ok)
          .catch(() => false)
      )
        break;
      await new Promise((r) => setTimeout(r, 200));
    }
    const p = await account("owner");
    await fill(p, "Organization name", "Orbital systems");
    await click(p, "Create workspace");
    await fill(p, "Project name", "Coast review");
    await click(p, "Create project");
    await click(p, "Requirements");
    await fill(p, "Key", "LEO");
    await fill(p, "Title", "Coast");
    await click(p, "Save scenario");
    await p.getByText("Coast", { exact: true }).first().waitFor();
    const imp = p.locator("form").filter({ hasText: "Import requirements" });
    await imp
      .locator("textarea")
      .fill(
        JSON.stringify([
          {
            key: "R1",
            title: "Battery reserve",
            scenario: "LEO",
            metric: "min_battery_wh",
            threshold: 1,
          },
        ]),
      );
    await click(p, "Import requirements");
    await wait(p, "Battery reserve");
    await fill(p, "Baseline name", "v1");
    await Promise.all([
      p.waitForResponse(
        (r) =>
          r.url().endsWith("/baselines") && r.request().method() === "POST",
      ),
      click(p, "Create baseline"),
    ]);
    await p.waitForTimeout(300);
    await click(p, "Campaigns");
    await fill(p, "Campaign key", "Regression");
    await click(p, "Run campaign");
    await wait(p, "Gate PASS");
    await click(p, "Traceability");
    await wait(p, "R1 v1");
    await wait(p, "PASS");
    await p.screenshot({ path: folder + "/matrix.jpg", fullPage: true });
    await click(p, "Evidence");
    await click(p, "Build evidence");
    await wait(p, "Download ZIP");
    const [download] = await Promise.all([
      p.waitForEvent("download"),
      p.getByText("Download ZIP").first().click(),
    ]);
    await download.saveAs(folder + "/bundle.zip");
    await p.locator("input[type=file]").setInputFiles(folder + "/bundle.zip");
    await click(p, "Verify ZIP");
    await wait(p, "Integrity verified");
    await click(p, "Audit Log");
    await wait(p, "evidence.download");
    await wait(p, "Hash chain verified");
    await click(p, "Admin / Settings");
    await fill(p, "Verified email", "reviewer@example.test");
    await p.locator("select[name=role]").first().selectOption("auditor");
    await click(p, "Issue invitation");
    await wait(p, "single-use code");
    const invite = (await p.locator("#notice").textContent()).split(" ").pop();
    const b = await account("reviewer");
    await fill(b, "Invitation code", invite);
    await click(b, "Accept invitation");
    await wait(b, "auditor");
    await click(b, "Evidence");
    await wait(b, "Download ZIP");
    assert.equal(await b.getByText("Build evidence").count(), 0);
    assert.equal(await b.locator("nav").getByText("Campaigns").count(), 0);
    await click(b, "Traceability");
    await wait(b, "R1 v1");
    await b.setViewportSize(mobile);
    assert.ok(
      await b.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    await b.screenshot({
      path: folder + "/auditor-mobile.jpg",
      fullPage: true,
    });
    await click(p, "HIL / SIL");
    await click(p, "Start self-check");
    await wait(p, "Watchdog activations");
    await click(p, "Dashboard");
    await wait(p, "Review queue");
    await click(p, "Traceability");
    await wait(p, "R1 v1");
    await wait(p, "PASS");
    await click(p, "Trust Center");
    await wait(p, "external audit required");
    await wait(p, "Change control");
    await click(p, "Dashboard");
    await wait(p, "Review queue");
    await p.screenshot({ path: folder + "/dashboard.jpg", fullPage: true });
    assert.deepEqual(errors, []);
    console.log(
      "Workspace, campaign, matrix, ZIP, audit, emulator and auditor passed",
    );
  } catch (e) {
    for (const c of browser.contexts())
      for (const p of c.pages()) {
        console.error(
          await p
            .locator("#alert")
            .textContent({ timeout: 500 })
            .catch(() => ""),
        );
        await p.screenshot({
          path: folder + "/error-" + browser.contexts().indexOf(c) + ".jpg",
        });
      }
    console.error(errors);
    throw e;
  } finally {
    await browser.close();
  }
}
main()
  .catch((e) => {
    console.error(e);
    process.exitCode = 1;
  })
  .finally(() => server.kill());
