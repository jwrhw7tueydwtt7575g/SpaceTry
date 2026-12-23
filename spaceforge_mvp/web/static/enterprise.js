"use strict";
const $ = (id) => document.getElementById(id),
  base = "/api/enterprise/v1/";
const esc = (x) =>
  String(x ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const json = (x) => esc(JSON.stringify(x, null, 2));
const pages = {},
  actions = {},
  roles = ["viewer", "auditor", "analyst", "engineer", "admin"];
let org = "",
  project = "",
  role = "",
  tab = "Dashboard",
  usage = {},
  poll,
  revision = 0;
const root = () => org + "/projects/" + project;
async function api(path, body, method = body === undefined ? "GET" : "POST") {
  const binary = body instanceof File;
  const r = await fetch(base + path, {
    method,
    headers: {
      "Content-Type": binary ? "application/zip" : "application/json",
    },
    body: binary ? body : JSON.stringify(body),
  });
  const result = await r.json().catch(() => ({}));
  if (!r.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "Request rejected (" + r.status + "). Check fields and access.",
    );
  return result;
}
const field = (name, label, initial = "", type = "text") =>
  "<label>" +
  esc(label) +
  '<input required name="' +
  name +
  '" type="' +
  type +
  '" value="' +
  esc(initial) +
  '"></label>';
const area = (name, label, value = "") =>
  '<label class="wide">' +
  esc(label) +
  '<textarea required name="' +
  name +
  '">' +
  esc(value) +
  "</textarea></label>";
const options = (items, value) =>
  items
    .map(
      (x) =>
        '<option value="' +
        esc(x.id ?? x) +
        '" ' +
        ((x.id ?? x) === value ? "selected" : "") +
        ">" +
        esc(x.name ?? x) +
        "</option>",
    )
    .join("");
const select = (name, label, items, value) =>
  "<label>" +
  label +
  '<select required name="' +
  name +
  '">' +
  options(items, value) +
  "</select></label>";
const form = (action, label, html = "") =>
  '<form data-action="' +
  action +
  '">' +
  html +
  "<button>" +
  label +
  "</button></form>";
const card = (name, body) =>
  "<article><h2>" + name + "</h2>" + body + "</article>";
const detail = (name, body) =>
  "<details><summary>" + name + "</summary>" + body + "</details>";
const link = (path, name) =>
  '<a download href="' + base + esc(path) + '">' + name + "</a> ";
const table = (cols, rows) =>
  rows.length
    ? '<div class="scroll"><table><thead><tr>' +
      cols.map((x) => "<th>" + esc(x) + "</th>").join("") +
      "</tr></thead><tbody>" +
      rows
        .map(
          (row) =>
            "<tr>" +
            row
              .map(
                (x, i) =>
                  '<td data-label="' +
                  esc(cols[i]) +
                  '"><div>' +
                  x +
                  "</div></td>",
              )
              .join("") +
            "</tr>",
        )
        .join("") +
      "</tbody></table></div>"
    : "<p>No records yet.</p>";
const notice = (x) => {
  $("notice").textContent = x;
};
function problem(e) {
  $("alert").textContent = e.message;
  window.scrollTo(0, 0);
}
function go(t) {
  tab = t;
  notice("");
  render().catch(problem);
}
async function init() {
  clearTimeout(poll);
  const token = ++revision;
  $("view").textContent = "Loading…";
  $("nav").replaceChildren();
  const enabled = await fetch("/api/enterprise/status").then((r) => r.json());
  if (token !== revision) return;
  if (!enabled.enabled) {
    $("view").textContent =
      "Verification workspaces are disabled on this server.";
    return;
  }
  let orgs = [];
  try {
    orgs = await api("organizations");
  } catch (e) {
    $("alert").textContent = e.message;
  }
  if (token !== revision) return;
  org = orgs.find((x) => x.id === org)?.id || orgs[0]?.id || "";
  role = orgs.find((x) => x.id === org)?.role || "";
  $("org").innerHTML = options(orgs, org);
  $("role").textContent = role;
  const info = org ? await api(org + "/projects") : { projects: [], usage: {} };
  if (token !== revision) return;
  usage = info.usage;
  project =
    info.projects.find((x) => x.id === project)?.id ||
    info.projects[0]?.id ||
    "";
  $("project").innerHTML = options(info.projects, project);
  if (
    !project &&
    !["Admin / Settings", "Trust Center", "Audit Log"].includes(tab)
  )
    tab = "Projects";
  await render();
}
$("org").onchange = () => {
  org = $("org").value;
  project = "";
  notice("");
  tab = "Dashboard";
  init().catch(problem);
};
$("project").onchange = () => {
  project = $("project").value;
  go("Dashboard");
};
const admin = () => ["owner", "admin"].includes(role),
  write = () => admin() || role === "engineer",
  run = () => write() || role === "analyst";
async function render() {
  clearTimeout(poll);
  const rev = ++revision;
  const tabs = [
    "Dashboard",
    "Projects",
    "Requirements",
    "Traceability",
    "Campaigns",
    "Runs / Reports",
    "Evidence",
    "HIL / SIL",
    "Audit Log",
    "Admin / Settings",
    "Trust Center",
  ].filter(
    (t) =>
      pages[t] &&
      (!["Audit Log"].includes(t) || admin() || role === "auditor") &&
      (!["Campaigns", "Runs / Reports", "HIL / SIL"].includes(t) ||
        role !== "auditor") &&
      (t !== "Evidence" || role !== "viewer") &&
      (project ||
        ["Projects", "Admin / Settings", "Trust Center", "Audit Log"].includes(
          t,
        )),
  );
  if (!tabs.includes(tab)) tab = tabs[0];
  $("nav").innerHTML = tabs
    .map(
      (t) =>
        "<button " +
        (t === tab ? 'aria-current="page"' : "") +
        ">" +
        t +
        "</button>",
    )
    .join("");
  $("nav")
    .querySelectorAll("button")
    .forEach((b) => (b.onclick = () => go(b.textContent)));
  $("view").textContent = "Loading…";
  $("nav")
    .querySelector("[aria-current]")
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  const html = await pages[tab]();
  if (rev === revision) $("view").innerHTML = "<h1>" + tab + "</h1>" + html;
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const fields = new FormData(f),
    data = Object.fromEntries(fields);
  if (f.dataset.action === "team") {
    data.people = fields.getAll("person");
    delete data.person;
  }
  f.querySelector("button").disabled = true;
  $("alert").textContent = "";
  notice("");
  try {
    const message = await actions[f.dataset.action](data);
    if (message !== false) {
      notice(message || "Saved");
      await init();
    }
  } catch (e) {
    problem(e);
  } finally {
    f.querySelector("button").disabled = false;
  }
});
const mfa = () =>
  form("confirm", "Confirm code", field("code", "Authenticator code")) +
  form("logout", "End federated session");
pages.Projects = () =>
  (org
    ? card(
        "Current workspace",
        "Workspace ID <code>" +
          esc(org) +
          "</code><br>" +
          esc(usage.used) +
          " of " +
          esc(usage.quota) +
          " campaign submissions used · " +
          esc(usage.retention) +
          " days of artifact retention" +
          (write()
            ? form("project", "Create project", field("name", "Project name"))
            : ""),
      )
    : '<p><a href="/?account=login">Sign in</a> or <a href="/?account=signup">create a Studio account</a> and verify your email. You can also use your organization’s identity provider.</p>') +
  card(
    "Studio account",
    form(
      "organization",
      "Create workspace",
      field("name", "Organization name"),
    ) +
      form(
        "accept",
        "Accept invitation",
        field("id", "Invitation code", "", "password"),
      ) +
      mfa(),
  ) +
  detail(
    "Federated sign-in",
    form("challenge", "Get challenge", field("id", "Workspace ID")) +
      form(
        "exchange",
        "Exchange signed assertion",
        field("org", "Workspace ID") +
          field("nonce", "Challenge") +
          area("assertion", "ID token or base64 signed SAML assertion"),
      ),
  );
actions.organization = async (d) => {
  org = (await api("organizations", d)).id;
  project = "";
};
actions.project = async (d) => {
  project = (await api(org + "/projects", d)).id;
  tab = "Dashboard";
};
actions.accept = async (d) => {
  org = (await api("accept", d)).id;
};
const workspaceId = (value) => {
  if (!/^[a-f0-9]{32}$/.test(value))
    throw Error("Enter the workspace ID from Projects.");
  return value;
};
actions.challenge = async (d) =>
  JSON.stringify(await api(workspaceId(d.id) + "/sso/challenge", {}));
actions.exchange = async ({ org: id, ...d }) => {
  org = (await api(workspaceId(id) + "/sso/exchange", d)).id;
};
actions.logout = async () => {
  await api("sso/logout", {});
};
actions.confirm = async (d) => {
  await api("mfa/confirm", d);
};
actions.enroll = async () =>
  "Add this secret to your authenticator, then confirm a code. " +
  (await api("mfa/enroll", {})).secret;
pages["Admin / Settings"] = async () => {
  let html = card(
    "Enterprise access",
    mfa() + form("enroll", "Enroll authenticator"),
  );
  if (!admin()) return html;
  const x = await api(org + "/admin");
  return (
    html +
    card(
      "Members",
      form(
        "invite",
        "Issue invitation",
        field("email", "Verified email", "", "email") +
          select("role", "Role", roles),
      ) +
        table(
          ["Email", "Role", "Status", "Access"],
          x.members.map((m) => [
            esc(m.email),
            esc(m.role),
            esc(m.status),
            m.role === "owner"
              ? "Owner"
              : form(
                  "member",
                  "Save",
                  hidden("id", m.id) +
                    select("role", "Role", roles, m.role) +
                    select(
                      "active",
                      "Access",
                      ["active", "inactive"],
                      m.status,
                    ),
                ),
          ]),
        ),
    ) +
    card(
      "Teams",
      form(
        "team",
        "Create team",
        field("name", "Team name") +
          "<fieldset><legend>Active members</legend>" +
          x.members
            .filter((m) => m.status === "active")
            .map(
              (m) =>
                '<label><input type="checkbox" name="person" value="' +
                esc(m.id) +
                '">' +
                esc(m.email) +
                "</label>",
            )
            .join("") +
          "</fieldset>",
      ) +
        table(
          ["Team", "Members"],
          x.teams.map((t) => [
            esc(t.name),
            esc(
              t.people
                .map(
                  (id) =>
                    x.members.find((m) => m.id === id)?.email ||
                    "Former member",
                )
                .join(", "),
            ),
          ]),
        ),
    ) +
    card(
      "API and SCIM keys",
      form(
        "key",
        "Create token",
        field("name", "Label") +
          field("scopes", "Comma-separated scopes", "trace") +
          field("hours", "Hours", 24, "number"),
      ) +
        table(
          ["Label", "Scopes", "Expires", ""],
          x.keys.map((k) => [
            esc(k.label),
            esc(k.scopes),
            new Date(k.expiry * 1000).toISOString(),
            form("revoke", "Revoke", hidden("id", k.id)),
          ]),
        ) +
        "SCIM Users endpoint <code>" +
        esc(base + org + "/scim/v2/Users") +
        "</code>",
    ) +
    (role === "owner"
      ? card(
          "Usage and retention",
          link(org + "/export", "Export workspace data") +
            form(
              "policy",
              "Update limits",
              field("quota", "Submission quota", usage.quota, "number") +
                field("retention", "Retention days", usage.retention, "number"),
            ),
        ) +
        detail(
          "Single sign-on · operator domain verification required",
          form(
            "sso",
            "Save connection",
            area(
              "config",
              "Connection JSON including pinned public key",
              JSON.stringify(
                x.sso || { protocol: "oidc", jit: false, mapping: {} },
                null,
                2,
              ),
            ),
          ),
        )
      : "")
  );
};
const hidden = (k, v) =>
  '<input type="hidden" name="' + k + '" value="' + esc(v) + '">';
actions.team = async (d) => {
  await api(org + "/teams", d);
};
actions.invite = async (d) =>
  "Send this single-use code privately. " +
  (await api(org + "/invitations", d)).invitation;
actions.key = async (d) =>
  "Copy this token now. " +
  (
    await api(org + "/keys", {
      ...d,
      scopes: d.scopes.split(",").map((s) => s.trim()),
    })
  ).token;
actions.revoke = async (d) => {
  await api(org + "/keys/" + d.id, undefined, "DELETE");
};
actions.member = async (d) => {
  await api(org + "/members", { ...d, active: d.active === "active" });
};
actions.policy = async (d) => {
  await api(org + "/policy", d);
};
actions.sso = async (d) => {
  await api(org + "/sso", JSON.parse(d.config));
};
let search = "";
actions.filter = async (d) => {
  search = d.search;
  return "Filter applied";
};
pages["Audit Log"] = async () => {
  const a = await api(org + "/audit?search=" + encodeURIComponent(search));
  return (
    card(
      a.valid ? "Hash chain verified" : "Integrity check FAILED",
      form(
        "filter",
        "Filter",
        '<label>Search<input name="search" value="' +
          esc(search) +
          '"></label>',
      ) +
        link(
          org + "/audit?format=csv&search=" + encodeURIComponent(search),
          "CSV",
        ) +
        link(org + "/audit?search=" + encodeURIComponent(search), "JSON") +
        link(org + "/access-review", "Access review"),
    ) +
    table(
      ["#", "UTC", "Actor", "Action", "Resource"],
      a.events
        .reverse()
        .map((e) => [
          e.seq,
          new Date(e.created * 1000).toISOString(),
          esc(e.actor),
          esc(e.action),
          esc(e.resource),
        ]),
    )
  );
};
window.addEventListener("DOMContentLoaded", () => init().catch(problem));
const downloads = (path, formats = ["csv", "json", "html", "pdf"]) =>
  '<div class="bar">' +
  formats.map((f) => link(path + "?format=" + f, f.toUpperCase())).join("") +
  "</div>";
const status = (x) => '<strong class="' + esc(x) + '">' + esc(x) + "</strong>";
const metrics = [
  "min_battery_wh",
  "fuel_kg",
  "fuel_used_kg",
  "probability",
  "final_altitude_m",
  "altitude_error_m",
  "pointing_deg",
  "max_temperature_k",
  "max_q_pa",
  "closest_m",
  "success",
  "runtime_s",
  "missed_deadlines",
  "max_jitter_s",
  "validation_failures",
];
pages.Requirements = async () => {
  const sections = [];
  for (const kind of ["scenarios", "requirements", "hazards"]) {
    const p = root() + "/records/" + kind,
      rows = await api(p);
    const title = {
      scenarios: "Scenarios and tests",
      requirements: "Requirements",
      hazards: "Hazards and FMEA",
    }[kind];
    let body =
      downloads(
        p,
        kind === "hazards" ? ["csv", "json", "html", "pdf"] : ["csv", "json"],
      ) +
      link(p + "?history=true", "Version history") +
      table(
        ["Key", "Title", "Definition"],
        rows.map((r) => [
          esc(r.key),
          esc(r.title),
          detail(
            "Fields",
            "<pre>" +
              json(r) +
              "</pre>" +
              (write()
                ? form(
                    "reviseRecord",
                    "Save revision",
                    hidden("kind", kind) +
                      hidden("key", r.key) +
                      area(
                        "revision",
                        "Edit definition or set archived to true",
                        JSON.stringify(r, null, 2),
                      ),
                  )
                : ""),
          ),
        ]),
      );
    if (write()) {
      body += form(
        "import",
        "Import " + kind,
        hidden("kind", kind) +
          select("format", "Format", ["json", "csv"]) +
          area("data", "Paste records as a JSON array or CSV with headers") +
          '<label><input type="checkbox" name="revise"> Save revisions to existing keys</label>',
      );
      const common =
        hidden("kind", kind) +
        field("key", "Key") +
        field("title", kind === "hazards" ? "Failure mode" : "Title");
      if (kind === "scenarios")
        body += form(
          "define",
          "Save scenario",
          common +
            select("engine", "Runner", ["analysis", "validation", "sil"]) +
            area(
              "config",
              "Runner settings · JSON (use {} for validation)",
              '{"mission":"leo","duration":60,"samples":4,"seed":1}',
            ),
        );
      if (kind === "requirements")
        body += form(
          "define",
          "Save requirement",
          common +
            field("scenario", "Scenario key") +
            select("metric", "Metric", metrics) +
            select("op", "Operator", [">=", "<=", "="]) +
            field("threshold", "Threshold") +
            field("tolerance", "Tolerance", "0"),
        );
      if (kind === "hazards")
        body += form(
          "define",
          "Save hazard",
          common +
            field("cause", "Cause") +
            field("effect", "Effect") +
            field("severity", "Severity 1–5") +
            field("likelihood", "Likelihood 1–5") +
            field("detection", "Detection difficulty 1–5"),
        );
    }
    sections.push(card(title, body));
  }
  return (
    sections.join("") +
    (write()
      ? card(
          "Freeze current definitions",
          form("baseline", "Create baseline", field("name", "Baseline name")),
        )
      : "")
  );
};
actions.reviseRecord = async (d) => {
  const record = JSON.parse(d.revision);
  if (record.key !== d.key) throw Error("The record key must stay the same.");
  await api(root() + "/records/" + d.kind, { data: [record], revise: true });
};
actions.import = async (d) => {
  const data = d.format === "json" ? JSON.parse(d.data) : d.data;
  await api(root() + "/records/" + d.kind, {
    format: d.format,
    data,
    revise: !!d.revise,
  });
};
actions.define = async ({ kind, engine, ...data }) => {
  if (engine) {
    data.config = JSON.parse(data.config);
    data.kind = engine;
  }
  await api(root() + "/records/" + kind, { data: [data], revise: false });
};
actions.baseline = async (d) => {
  await api(root() + "/baselines", d);
};
pages.Traceability = async () => {
  const x = await api(root() + "/matrix");
  return (
    downloads(root() + "/matrix") +
    table(
      [
        "Requirement",
        "Scenario",
        "Criterion",
        "Measured",
        "Result",
        "Evidence",
      ],
      x.rows.map((r) => [
        esc(r.key) + " v" + r.version,
        esc(r.scenario),
        esc([r.metric, r.op, r.threshold, "±", r.tolerance].join(" ")),
        esc(r.measured ?? "—"),
        status(r.status),
        esc([r.run, r.run_hash, ...r.evidence].filter(Boolean).join(" ")),
      ]),
    ) +
    card(
      "Review queue",
      "Revalidate " +
        esc(x.revalidate.join(", ") || "—") +
        "<br>Unlinked scenarios " +
        esc(x.orphan_tests.join(", ") || "—"),
    ) +
    card(
      "Risk register",
      "Custom priority number = severity × likelihood × detection difficulty. Each runs from 1 (low) to 5 (high)." +
        table(
          ["Failure mode", "RPN", "Review", "Mitigations"],
          x.hazards.map((h) => [
            esc(h.title),
            h.rpn,
            esc(h.review),
            esc(h.mitigations),
          ]),
        ),
    )
  );
};
const runs = () => api(root() + "/campaigns");
function nextPoll() {
  clearTimeout(poll);
  poll = setTimeout(() => {
    if (document.activeElement?.closest("#view form")) return nextPoll();
    render().catch(problem);
  }, 1200);
}
function listJobs(jobs) {
  if (jobs.some((x) => ["running", "queued"].includes(x.state))) nextPoll();
  return table(
    ["Campaign", "State", "Progress", "Gate", "Action"],
    jobs.map((j) => [
      esc(j.name),
      esc(j.state),
      '<progress max="100" value="' +
        j.progress +
        '"></progress> ' +
        j.progress +
        "%",
      status(j.gate || "—"),
      j.state === "completed"
        ? form("openRun", "View report", hidden("id", j.id))
        : run() && ["queued", "running"].includes(j.state)
          ? form("cancel", "Cancel", hidden("id", j.id))
          : "—",
    ]),
  );
}
let selected = "";
actions.openRun = async (d) => {
  selected = d.id;
  tab = "Runs / Reports";
  return "Selected " + selected;
};
actions.cancel = async (d) => {
  await api(root() + "/campaigns/" + d.id + "/cancel", {});
};
actions.start = async ({ limits, cases, ...d }) => {
  const x = await api(root() + "/campaigns", {
    ...d,
    limits: JSON.parse(limits),
    scenarios: cases.split(",").map((k) => k.trim()),
    baseline: d.baseline === "current" ? "" : d.baseline,
    compare: d.compare === "none" ? "" : d.compare,
  });
  selected = x.id;
  tab = "Runs / Reports";
  return "Queued " + x.id;
};
pages.Campaigns = async () => {
  const [cases, baselines, jobs] = await Promise.all([
    api(root() + "/records/scenarios"),
    api(root() + "/baselines"),
    runs(),
  ]);
  return (
    listJobs(jobs) +
    (run()
      ? card(
          "Build a campaign",
          cases.length
            ? "<p>Select tests by key. Configure sample counts, dispersions and faults in Requirements → Scenarios.</p>" +
                form(
                  "start",
                  "Run campaign",
                  field("name", "Campaign key") +
                    field(
                      "cases",
                      "Scenario keys, comma-separated",
                      cases.map((c) => c.key).join(","),
                    ) +
                    select("baseline", "Definitions", [
                      "current",
                      ...baselines,
                    ]) +
                    select("compare", "Compare with", [
                      "none",
                      ...jobs
                        .filter((j) => j.state === "completed")
                        .map((j) => ({
                          id: j.id,
                          name: j.name + " · " + j.id.slice(0, 8),
                        })),
                    ]) +
                    field("workers", "Workers (1–2)", 1, "number") +
                    field("timeout", "Timeout (s)", 300, "number") +
                    field("delay", "Start delay (s)", 0, "number") +
                    field("retries", "Retries", 0, "number") +
                    area(
                      "limits",
                      "Absolute change limits by metric · JSON",
                      "{}",
                    ),
                )
            : "Add a scenario in Requirements first.",
        )
      : "")
  );
};
pages["Runs / Reports"] = async () => {
  const jobs = await runs();
  if (!jobs.some((j) => j.id === selected)) selected = jobs[0]?.id;
  if (!selected) return "<p>No campaigns yet.</p>";
  const p = root() + "/campaigns/" + selected,
    x = await api(p),
    z = x.result;
  if (x.state !== "completed")
    return (
      card(
        esc(x.config.plan.name),
        esc(x.state) + " " + x.progress + "% " + esc(z.error),
      ) + listJobs(jobs)
    );
  return (
    card(
      esc(x.config.plan.name) + " · Gate " + status(z.gate),
      downloads(p, ["json", "csv", "html", "pdf", "junit", "manifest"]) +
        "<p><code>" +
        esc(z.reproduce) +
        "</code></p><code>" +
        esc(z.manifest_sha256) +
        "</code>",
    ) +
    table(
      ["Test", "Metric", "Reference", "Candidate", "Δ", "Limit", "Decision"],
      z.comparison.map((r) => [
        esc(r.scenario),
        esc(r.metric),
        esc(r.baseline ?? "—"),
        esc(r.candidate ?? "—"),
        esc(r.delta ?? "—") +
          (r.limit > 0 && r.delta != null
            ? '<br><meter min="0" max="' +
              Math.max(r.limit, Math.abs(r.delta)) +
              '" value="' +
              Math.abs(r.delta) +
              '"></meter>'
            : ""),
        esc(r.limit),
        status(r.status),
      ]),
    ) +
    detail(
      "Scenario results, confidence intervals and logs",
      "<pre>" + json(z.scenarios) + "</pre>",
    ) +
    listJobs(jobs)
  );
};
pages.Dashboard = async () => {
  const x = await api(root() + "/matrix"),
    jobs = role === "auditor" ? [] : await runs();
  const last = jobs.find((j) => j.gate);
  return (
    '<div class="stats">' +
    [
      ["Requirements", x.rows.length],
      ["Passed", x.rows.filter((y) => y.status === "PASS").length],
      ["Stale", x.rows.filter((y) => y.status === "STALE").length],
      ["Latest gate", last?.gate || "—"],
    ]
      .map(([k, v]) => card(k, "<b>" + esc(v) + "</b>"))
      .join("") +
    "</div>" +
    card(
      "Review queue",
      "Revalidate " +
        esc(x.revalidate.join(", ") || "—") +
        "<br>Unlinked tests " +
        esc(x.orphan_tests.join(", ") || "—") +
        form("trace", "View traceability"),
    ) +
    (role === "auditor"
      ? ""
      : card("Recent campaigns", listJobs(jobs.slice(0, 5)))) +
    (pages.Evidence && role !== "viewer" ? await evidenceList() : "")
  );
};
actions.trace = async () => {
  tab = "Traceability";
  return "Current definitions";
};
async function evidenceList() {
  const items = await api(root() + "/evidence");
  return card(
    "Evidence packages",
    table(
      ["Campaign ID", "SHA-256", "Expires (UTC)", "Package"],
      items.map((i) => [
        esc(i.job),
        esc(i.sha256),
        new Date(i.expires * 1000).toISOString(),
        link(root() + "/evidence/" + i.id, "Download ZIP"),
      ]),
    ),
  );
}
pages.Evidence = async () => {
  const items = run()
    ? (await runs()).filter((j) => j.state === "completed")
    : [];
  return (
    (items.length
      ? card(
          "Package a completed campaign",
          form(
            "bundle",
            "Build evidence",
            select(
              "job",
              "Campaign",
              items.map((j) => ({
                id: j.id,
                name: j.name + " · " + j.id.slice(0, 8),
              })),
              selected,
            ),
          ),
        )
      : "") +
    (await evidenceList()) +
    card(
      "Verify a package",
      "Unsigned bundles provide checksums only. Signed bundles require an operator-pinned verification key." +
        form(
          "verify",
          "Verify ZIP",
          '<label>Evidence ZIP<input type="file" required name="zip" accept=".zip"></label>',
        ),
    )
  );
};
actions.bundle = async (d) =>
  "Package SHA-256 " + (await api(root() + "/evidence", d)).sha256;
actions.verify = async (d) => {
  const x = await api("verify", d.zip);
  return "Integrity verified · " + x.signature + " · " + x.sha256;
};
pages["HIL / SIL"] = async () => {
  const jobs = (await runs()).filter((j) => j.name.startsWith("ADCS-"));
  const latest = jobs[0]
    ? await api(root() + "/campaigns/" + jobs[0].id)
    : null;
  const obs =
    latest?.result?.scenarios?.[latest.config.plan.scenarios[0]]?.data ||
    latest?.result?.live;
  return (
    card(
      "Attitude loop · local emulator",
      "The reference controller exchanges CCSDS packets in memory. Real-time mode measures this host. Fixed mode uses simulated time. No hardware is connected." +
        (write()
          ? form(
              "selfcheck",
              "Start self-check",
              select("clock", "Clock", ["fixed", "realtime"]) +
                field("cycles", "Cycles", 40, "number") +
                field("dt", "Period (s)", "0.1") +
                field("timeout", "Watchdog (s)", "0.5") +
                field("loss", "Loss probability", "0") +
                field("duplicate", "Duplicate probability", "0"),
            )
          : ""),
    ) +
    (obs
      ? card(
          "Packet and timing report",
          "Cycles " +
            esc(obs.cycles) +
            " · Watchdog activations " +
            esc(obs.watchdog) +
            (obs.watchdog
              ? ' <strong class="FAIL">Command timeout · zero torque applied</strong>'
              : "") +
            " · Rejected duplicates " +
            esc(obs.duplicates_rejected) +
            " · Lost " +
            esc(obs.loss) +
            " · Invalid " +
            esc(obs.errors) +
            "<pre>" +
            json(obs.timing) +
            "</pre>" +
            link(
              root() + "/campaigns/" + latest.id,
              "Download capture and report",
            ),
        )
      : "") +
    listJobs(jobs) +
    detail(
      "External transports",
      "Use a loopback UDP or TCP listener with the SDK, or the binary WebSocket at /api/analysis/sil. Configure channel mappings in a SIL scenario under Requirements.",
    )
  );
};
actions.selfcheck = async (config) => {
  const key = "ADCS-" + Date.now();
  await api(root() + "/records/scenarios", {
    data: [{ key, title: "Attitude self-check", kind: "sil", config }],
  });
  selected = (
    await api(root() + "/campaigns", {
      name: key,
      scenarios: [key],
      timeout: 900,
    })
  ).id;
  return "Self-check queued";
};
pages["Trust Center"] = async () => {
  const info = await api("controls");
  return (
    card(
      "Assurance boundary",
      "<strong>" + esc(info.status) + "</strong><p>" + esc(info.scope) + "</p>",
    ) +
    card(
      "Control review",
      table(
        ["Area", "Implemented", "Evidence", "Operator action"],
        info.controls.map((x) => [
          esc(x.area) + "<br>" + esc(x.criteria + " · " + x.annex),
          esc(x.implementation),
          esc(x.evidence),
          esc(x.review),
        ]),
      ),
    ) +
    card(
      "How data moves",
      "Your browser → same-origin API → workspace database → bounded worker → private evidence storage. Local mode uses SQLite and files. Hosted mode adds PostgreSQL, Redis and object storage. The operator selects the infrastructure, identity provider and backup services.",
    ) +
    card(
      "Service providers and data protection",
      "The optional CommandCode parser receives the Studio prompt and parsing context when configured. Review any enabled identity and payment providers before use. Verify TLS, storage encryption, private backups and recovery objectives with the operator.",
    ) +
    card(
      "Incident reporting",
      "Report issues privately to the deployment administrator. Include affected versions and redacted steps. Never send secrets or mission files. The response lead should contain access, preserve evidence, assess impact and coordinate recovery and notifications.",
    ) +
    card(
      "Privacy and contracts",
      "Obtain export-control, ITAR, EAR, residency and privacy review before uploading controlled data. Resolve GDPR and DPDP obligations with counsel. DPA, MSA and SLA outlines in the deployment documentation are templates requiring legal review.",
    ) +
    (role === "auditor" || admin()
      ? link(org + "/access-review", "Download access review")
      : "")
  );
};
