// Run against a fresh local Studio server with the offline parser.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");
async function main() {
  const out = fs.mkdtempSync("runs/encounter-smoke-");
  const browser = await chromium.launch({
    args: ["--enable-unsafe-swiftshader"],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.name));
    page.setDefaultTimeout(60000);
    await page.goto("http://127.0.0.1:18184");
    const click = (id) => page.locator("#" + id).click();
    const checkWidth = async () =>
      assert.ok(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
    await click("analysisBtn");
    await page.locator('[data-pane="aResearch"]').click();
    await page.waitForSelector("#researchTool option", {state:"attached"});
    for (const name of ["conjunction","geomagnetic","gravity_field","earth_orientation","aerodynamics","filter_consistency","uq"]) {
      await page.selectOption("#researchTool",name);
      await click("researchRun");
      await page.waitForFunction(()=>document.querySelector("#researchOutput").textContent.length>0);
    }
    await page.screenshot({path:out+"/engineering.png"});
    await page.setViewportSize({width:390,height:844});
    await checkWidth();
    assert.ok(await page.evaluate(()=>document.querySelector("#analysis").scrollWidth<=document.querySelector("#analysis").clientWidth));
    await page.screenshot({path:out+"/engineering-mobile.png"});
    await page.keyboard.press("Escape");
    await page.setViewportSize({width:1440,height:900});
    await page.fill("#promptInput", "Study the 2029 Apophis encounter");
    await click("parseBtn");
    await page.waitForSelector("#studyContent output");
    await page.locator("#studyContent input").press("End");
    assert.match(await page.textContent("#studyContent output"), /22:00 TDB/);
    await page.screenshot({ path: out + "/apophis.png" });
    await page.setViewportSize({ width: 390, height: 844 });
    await checkWidth();
    assert.ok(
      await page.evaluate(
        () =>
          document.querySelector("#flybyStudy").scrollWidth <=
          document.querySelector("#flybyStudy").clientWidth,
      ),
    );
    await page.screenshot({ path: out + "/mobile.png" });
    await page.keyboard.press("Escape");
    await page.check("#localOnly");
    await page.fill(
      "#promptInput",
      "Launch into a 400 km orbit with 4 small asteroids at 0.5 km/s, seed 12, train for 2 attempts.",
    );
    await click("parseBtn");
    await page.waitForSelector("#preflight .screening");
    await checkWidth();
    assert.equal(await page.inputValue("#seed"), "12");
    assert.equal(
      await page.inputValue("#asteroidRows [data-field=speed_mps]"),
      "500",
    );
    await page.setViewportSize({ width: 1440, height: 900 });
    await click("previewBtn");
    await page.waitForSelector("#planCheck .screening");
    await page.locator("#planCheck .screening summary").click();
    await page.screenshot({ path: out + "/preview.png" });
    await click("analysisBtn");
    await page.waitForFunction(() =>
      document.querySelector("#aOrigin").textContent.includes("From Studio"),
    );
    assert.equal(await page.inputValue("#aSetup [name=seed]"), "12");
    await page.fill("#aSetup [name=duration]", "30");
    await click("aRun");
    await page.waitForSelector("#aMetrics strong");
    const pending = page.waitForEvent("download");
    await click("aScenario");
    await (await pending).saveAs(out + "/scenario.json");
    const [scenario] = JSON.parse(
      fs.readFileSync(out + "/scenario.json", "utf8"),
    );
    assert.equal(scenario.config.seed, 12);
    assert.equal(
      scenario.config.studio_hash,
      await page.evaluate(() => SF.player.scene.verification.spec_hash),
    );
    await click("aClose");
    await click("startBtn");
    await click("viewReportBtn");
    await page.waitForSelector("#verification .screening");
    assert.equal(
      await page.evaluate(
        () => SF.player.session.report.final_performance.attempts,
      ),
      2,
    );
    await page.waitForSelector(".pilot-case");
    assert.equal(await page.locator(".pilot-case").count(), 3);
    await page.locator("#toast").waitFor({state:"hidden"});
    await page
      .locator(".pilot-comparison")
      .screenshot({ path: out + "/comparison.png" });
    assert.deepEqual(errors, []);
    console.log(
      "Offline prompt, reference screening, training, report and JPL study passed",
      out,
    );
  } finally {
    await browser.close();
  }
}
main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
