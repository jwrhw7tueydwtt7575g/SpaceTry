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
  ENTERPRISE_SIGNING_KEY_FILE: "",
  ENTERPRISE_VERIFY_KEY_FILE: "",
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
if (process.env.SMOKE_SIGNED === "1") {
  const { privateKey, publicKey } =
    require("node:crypto").generateKeyPairSync("ed25519");
  env.ENTERPRISE_SIGNING_KEY_FILE = folder + "/test-sign.pem";
  env.ENTERPRISE_VERIFY_KEY_FILE = folder + "/test-verify.pem";
  fs.writeFileSync(
    env.ENTERPRISE_SIGNING_KEY_FILE,
    privateKey.export({ type: "pkcs8", format: "pem" }),
    { mode: 0o600 },
  );
  fs.writeFileSync(
    env.ENTERPRISE_VERIFY_KEY_FILE,
    publicKey.export({ type: "spki", format: "pem" }),
    { mode: 0o600 },
  );
  process.on("exit", () =>
    fs.rmSync(env.ENTERPRISE_SIGNING_KEY_FILE, { force: true }),
  );
}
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
    p.on("dialog", (dialog) => dialog.accept());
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
    await click(p, "Projects");
    await wait(p, "Selected");
    await click(p, "Requirements");
    await wait(p, "No records yet");
    await p.getByText("Create scenario", { exact: true }).click();
    await click(p, "Save scenario");
    assert.ok(
      await p.locator("form[data-action=define] input:invalid").count(),
    );
    assert.equal(await p.locator("main h1").count(), 1);
    assert.equal(
      await p.locator("nav [aria-current]").textContent(),
      "Requirements",
    );
    assert.ok(await p.locator("a.skip").count());
    await fill(p, "Key", "LEO");
    await fill(p, "Title", "Coast");
    await click(p, "Save scenario");
    await p.getByText("Coast", { exact: true }).first().waitFor();
    await p
      .locator("summary")
      .filter({ hasText: "Import requirements" })
      .click();
    const imp = p.locator("form").filter({ hasText: "Import requirements" });
    await imp.locator("textarea").fill(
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
    await imp.getByRole("button", { name: "Preview import" }).click();
    await wait(p, "Preview only");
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
    await p.locator("[name=outcome]").selectOption("FAIL");
    await wait(p, "0 matching rows");
    await p.locator("[name=outcome]").selectOption("PASS");
    await p.locator("#find").fill("LEO");
    await wait(p, "1 matching rows");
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
    await wait(
      p,
      "Integrity verified · " +
        (env.ENTERPRISE_SIGNING_KEY_FILE ? "Ed25519" : "unsigned"),
    );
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
    await b.locator("summary").filter({ hasText: "Gate PASS" }).click();
    await b.locator("[name=decision]").selectOption("approve");
    await fill(b, "Review comment", "Reviewed <img src=x onerror=alert(1)>");
    await click(b, "Record decision");
    await wait(b, "Independent decision recorded");
    await b.locator("summary").filter({ hasText: "Gate PASS" }).click();
    await wait(b, "Reviewed by");
    assert.equal(await b.locator("#view img").count(), 0);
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
    for (const role of ["engineer", "viewer"]) {
      await fill(p, "Verified email", role + "@example.test");
      await p.locator("select[name=role]").first().selectOption(role);
      await click(p, "Issue invitation");
      await wait(p, "single-use code");
      const code = (await p.locator("#notice").textContent()).split(" ").pop();
      const user = await account(role);
      await fill(user, "Invitation code", code);
      await click(user, "Accept invitation");
      await user.locator("#role").filter({ hasText: role }).waitFor();
      await click(user, "Requirements");
      await wait(user, "Battery reserve");
      assert.equal(
        await user.getByText("Create scenario", { exact: true }).count(),
        role === "engineer" ? 1 : 0,
      );
      await click(user, "Campaigns");
      await wait(user, "Regression");
      assert.equal(
        await user.getByRole("button", { name: "Run campaign" }).count(),
        role === "engineer" ? 1 : 0,
      );
      assert.equal(await user.locator("nav").getByText("Audit Log").count(), 0);
      if (role === "viewer") await wait(user, "Read-only viewer");
    }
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
    await p.setViewportSize(mobile);
    for (const section of [
      "Projects",
      "Requirements",
      "Traceability",
      "Campaigns",
      "Runs / Reports",
      "Evidence",
      "Audit Log",
      "Admin / Settings",
      "HIL / SIL",
      "Trust Center",
    ]) {
      await click(p, section);
      await p.locator("main h1").filter({ hasText: section }).waitFor();
      assert.ok(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        section,
      );
      assert.equal(
        await p.locator("nav [aria-current]").textContent(),
        section,
      );
      assert.equal(
        await p
          .locator("main input:not([type=hidden]), main select,main textarea")
          .evaluateAll(
            (nodes) => nodes.filter((x) => !x.labels?.length).length,
          ),
        0,
      );
    }
    assert.deepEqual(errors, []);
    console.log(
      "Workspace, campaign, matrix, ZIP, audit, emulator and four roles passed",
    );
  } catch (e) {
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
