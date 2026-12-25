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
  projects = [],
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
  $("secretCopy")?.remove();
  $("notice").textContent = x;
  if (x && $("notice").getBoundingClientRect().bottom < 0)
    $("notice").scrollIntoView({ block: "start" });
};
function problem(e) {
  $("loading").textContent = "";
  $("alert").textContent =
    e instanceof SyntaxError
      ? "Invalid JSON. Check quotes, commas and brackets."
      : e.message;
  window.scrollTo(0, 0);
}
function go(t) {
  $("alert").textContent = "";
  tab = t;
  notice("");
  render().catch(problem);
}
async function init() {
  clearTimeout(poll);
  const token = ++revision;
  $("loading").textContent = "Loading…";
  $("nav").replaceChildren();
  $("permission").textContent = "";
  const enabled = await fetch("/api/enterprise/status").then((r) => r.json());
  if (token !== revision) return;
  if (!enabled.enabled) {
    $("loading").textContent = "";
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
  $("org").replaceChildren(
    ...orgs.map((x) => new Option(x.name, x.id, false, x.id === org)),
  );
  $("role").textContent = role || "No workspace";
  const info = org ? await api(org + "/projects") : { projects: [], usage: {} };
  if (token !== revision) return;
  usage = info.usage;
  project =
    info.projects.find((x) => x.id === project)?.id ||
    info.projects[0]?.id ||
    "";
  projects = info.projects;
  $("project").replaceChildren(
    ...projects.map((x) => new Option(x.name, x.id, false, x.id === project)),
  );
  if (
    !project &&
    !["Admin / Settings", "Trust Center", "Audit Log"].includes(tab)
  )
    tab = "Projects";
  await render();
}
$("org").onchange = () => {
  $("view").replaceChildren();
  auditFilters = {};
  cursor = 0;
  org = $("org").value;
  project = "";
  notice("");
  tab = "Dashboard";
  init().catch(problem);
};
$("project").onchange = () => {
  $("view").replaceChildren();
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
    "HIL / SIL",
    "Evidence",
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
  if (
    !$("nav").querySelector("[aria-current]") ||
    $("nav").querySelector("[aria-current]").textContent !== tab
  )
    $("nav").innerHTML = tabs
      .map(
        (t) =>
          (({
            Projects: "<small>Define</small>",
            Campaigns: "<small>Execute</small>",
            Evidence: role === "auditor" ? "<small>Execute</small>" : "",
            "Audit Log": "<small>Govern</small>",
            "Admin / Settings": !tabs.includes("Audit Log")
              ? "<small>Govern</small>"
              : "",
          })[t] || "") +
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
  $("loading").textContent = "Loading…";
  if (matchMedia("(max-width: 780px)").matches) {
    const active = $("nav").querySelector("[aria-current]");
    if (active) $("nav").scrollLeft = active.offsetLeft - 12;
  }
  let html;
  try {
    html = await pages[tab]();
  } catch (e) {
    if (rev === revision) problem(e);
    return;
  }
  if (rev !== revision) return;
  $("loading").textContent = "";
  $("permission").textContent =
    role && !write()
      ? {
          viewer:
            "Read-only viewer. Editing, execution and packages require additional permissions.",
          auditor:
            "Auditor access. Review completed results and inspect evidence. Editing and execution are restricted.",
          analyst:
            "Analyst access. Run existing scenarios. Definition changes require an engineer.",
        }[role] || ""
      : "";
  $("view").innerHTML = '<h1 tabindex="-1">' + esc(tab) + "</h1>" + html;
  if (
    $("view").querySelector("progress") &&
    $("view").querySelector("[data-active]")
  )
    nextPoll();
  if (document.activeElement === document.body)
    $("view").querySelector("h1").focus({ preventScroll: true });
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  if (f.getAttribute("aria-busy") === "true") return;
  const action = f.dataset.action;
  const confirmText = {
    baseline: "Freeze the current definitions?",
    cancel: "Cancel this campaign?",
    review: "Record this final independent decision?",
    member: "Change member access?",
    revoke: "Revoke this token?",
    policy: "Update retention and quota?",
    sso: "Replace sign-in settings?",
    enroll: "Start authenticator enrollment?",
  }[action];
  if (confirmText && !confirm(confirmText)) return;
  const fields = new FormData(f),
    data = Object.fromEntries(fields);
  if (action === "start") data.cases = fields.getAll("cases").join(",");
  if (f.dataset.action === "team") {
    data.people = fields.getAll("person");
    delete data.person;
  }
  const submit = e.submitter || f.querySelector("button");
  const label = submit.textContent,
    rev = revision;
  submit.disabled = true;
  submit.textContent = "Working…";
  f.setAttribute("aria-busy", "true");
  clearTimeout(poll);
  $("alert").textContent = "";
  notice("");
  try {
    const message = await actions[action](data, submit.value);
    if (rev !== revision) return;
    if (message !== false) {
      notice(message || "Saved");
      if (
        [
          "organization",
          "project",
          "accept",
          "exchange",
          "logout",
          "confirm",
          "policy",
        ].includes(action)
      )
        await init();
      else await render();
      if (
        ["key", "invite", "enroll"].includes(action) &&
        $("notice").textContent === message
      ) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = "Copy once";
        button.onclick = async () => {
          try {
            await navigator.clipboard.writeText(message.split(" ").at(-1));
            notice("Copied and hidden.");
          } catch {
            problem(Error("Clipboard unavailable. Copy manually."));
          }
        };
        $("notice").after(button);
        button.id = "secretCopy";
      }
    }
  } catch (e) {
    if (rev === revision)
      problem(
        action === "verify" ? Error("Package rejected. " + e.message) : e,
      );
  } finally {
    submit.disabled = false;
    submit.textContent = label;
    f.removeAttribute("aria-busy");
  }
});
const mfa = () =>
  form("confirm", "Confirm code", field("code", "Authenticator code")) +
  form("logout", "End federated session");
actions.selectProject = async ({ id }) => {
  project = id;
  $("project").value = id;
  tab = "Dashboard";
  return "Project selected";
};
pages.Projects = () =>
  (org
    ? card(
        "Current workspace",
        "Workspace ID <code>" +
          esc(org) +
          '</code> <button type="button" class="copy">Copy</button><br>' +
          esc(usage.used) +
          " of " +
          esc(usage.quota) +
          " campaign submissions used · " +
          esc(usage.retention) +
          " days of artifact retention" +
          table(
            ["Project", "ID", "Workspace"],
            projects.map((x) => [
              esc(x.name),
              copyValue(x.id),
              x.id === project
                ? "Selected"
                : form("selectProject", "Open project", hidden("id", x.id)),
            ]),
          ) +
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
      "Invitations",
      form(
        "invite",
        "Issue invitation",
        field("email", "Verified email", "", "email") +
          select("role", "Role", roles),
      ),
    ) +
    card(
      "Members",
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
                  select("active", "Access", ["active", "inactive"], m.status),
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
      hours: Number(d.hours),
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
  numbers(d, ["retention", "quota"]);
  await api(org + "/policy", d);
};
actions.sso = async (d) => {
  const config = JSON.parse(d.config);
  if (
    !config ||
    !["oidc", "saml"].includes(config.protocol) ||
    ("mapping" in config &&
      (typeof config.mapping !== "object" ||
        !config.mapping ||
        Array.isArray(config.mapping)))
  )
    throw Error("Use protocol oidc or saml and a role mapping object.");
  await api(org + "/sso", config);
};
let auditFilters = {},
  cursor = 0;
actions.filter = async (d) => {
  auditFilters = d;
  cursor = 0;
  return "Filters applied";
};
actions.auditPage = async (d) => {
  cursor = Number(d.before);
  return cursor ? "Older events" : "Latest events";
};
pages["Audit Log"] = async () => {
  const { date, ...fields } = auditFilters;
  const params = new URLSearchParams(fields);
  if (date) params.set("since", Date.parse(date) / 1000);
  const path = org + "/audit?" + params;
  const a = await api(path + "&limit=50&before=" + cursor);
  return (
    card(
      a.valid
        ? "Hash chain verified"
        : status("FAIL") + " Integrity check failed",
      form(
        "filter",
        "Filter",
        ["action", "actor_id", "resource", "search"]
          .map((k) =>
            optional(
              k,
              k === "actor_id" ? "Actor" : k[0].toUpperCase() + k.slice(1),
              fields[k] || "",
            ),
          )
          .join("") + optional("date", "Since (UTC)", date || "", "date"),
      ) +
        link(path + "&format=csv", "CSV") +
        link(path, "JSON") +
        link(org + "/access-review", "Access review"),
    ) +
    table(
      ["#", "UTC", "Actor", "Action", "Resource"],
      [...a.events]
        .reverse()
        .map((e) => [
          esc(e.seq),
          new Date(e.created * 1000).toISOString(),
          esc(e.actor),
          esc(e.action),
          detail(esc(e.resource), "<pre>" + json(e) + "</pre>"),
        ]),
    ) +
    '<div class="bar">' +
    (cursor ? form("auditPage", "Latest events", hidden("before", 0)) : "") +
    (a.events.length === 50
      ? form("auditPage", "Older events", hidden("before", a.events[0].seq))
      : "") +
    "</div>"
  );
};
window.addEventListener("DOMContentLoaded", () => init().catch(problem));
const downloads = (path, formats = ["csv", "json", "html", "pdf"]) =>
  '<div class="bar">' +
  formats.map((f) => link(path + "?format=" + f, f.toUpperCase())).join("") +
  "</div>";
const status = (x) =>
  '<strong class="badge ' + esc(x) + '">' + esc(x) + "</strong>";
const optional = (...args) => field(...args).replace("required ", "");
const copyValue = (value) =>
  "<code>" +
  esc(value) +
  '</code> <button class="copy" type="button">Copy</button>';
document.addEventListener("click", async (e) => {
  if (!e.target.matches(".copy")) return;
  try {
    await navigator.clipboard.writeText(
      e.target.previousElementSibling.textContent,
    );
    notice("Copied to clipboard.");
    e.target.textContent = "Copied";
  } catch {
    problem(Error("Clipboard unavailable. Select and copy the value."));
  }
});
const filters = () =>
  '<div class="bar"><label>Find requirement or scenario<input type="search" id="find"></label>' +
  (tab === "Traceability"
    ? select("outcome", "Status", [
        "All",
        "PASS",
        "FAIL",
        "REVIEW",
        "STALE",
        "UNAVAILABLE",
        "SKIPPED",
      ]).replace("required ", "")
    : "") +
  '<span role="status" id="matches"></span></div>';
document.addEventListener("input", (e) => {
  if (e.target.closest("#view form")) e.target.form.dataset.dirty = "true";
  if (e.target.name === "engine") {
    const settings = e.target.form.elements.config;
    if (!settings.dataset.edited)
      settings.value =
        e.target.value === "analysis" ? settings.defaultValue : "{}";
  }
  if (e.target.name === "config") e.target.dataset.edited = "true";
  if (!e.target.matches("#find,[name=outcome]")) return;
  const outcome = document.querySelector("[name=outcome]")?.value || "All";
  let n = 0;
  for (const row of document.querySelectorAll("#view tbody tr")) {
    if (tab === "Traceability" && !row.querySelector(".badge")) continue;
    row.hidden =
      !row.textContent.toLowerCase().includes($("find").value.toLowerCase()) ||
      (outcome !== "All" &&
        row.querySelector(".badge")?.textContent !== outcome);
    if (!row.hidden) n++;
  }
  $("matches").textContent = n + " matching rows";
});
const numbers = (d, keys) => {
  for (const k of keys)
    if (k in d) {
      if (!String(d[k]).trim() || !Number.isFinite(Number(d[k])))
        throw Error("Enter a finite number for " + k);
      d[k] = Number(d[k]);
    }
};
const metrics = [
  "range_difference_m", "time_difference_s", "max_position_error_m",
  "pass_count",
  "access_duration_s",
  "position_error_m",
  "covariance_psd",
  "delta_v_error_mps",
  "watchdog_cycles",
  "rejected_commands",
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
      rows = await api(p + "?metadata=true");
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
        rows.map(({ version, digest, ...r }) => [
          esc(r.key) +
            " v" +
            esc(version) +
            (kind === "hazards"
              ? " · RPN " + esc(r.severity * r.likelihood * r.detection)
              : ""),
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
                      hidden("version", version) +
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
      body += detail(
        "Import " + kind,
        form(
          "import",
          "Import " + kind,
          hidden("kind", kind) +
            select("format", "Format", ["json", "csv"]) +
            area("data", "Paste records as a JSON array or CSV with headers") +
            '<label><input type="checkbox" name="revise"> Save revisions to existing keys</label><button value="preview">Preview import</button>',
        ),
      );
      const common =
        hidden("kind", kind) +
        field("key", "Key") +
        field("title", kind === "hazards" ? "Failure mode" : "Title");
      const createStart = body.length;
      if (kind === "scenarios")
        body += form(
          "define",
          "Save scenario",
          common +
            select("engine", "Runner", [
              "analysis",
              "validation",
              "sil",
              "apophis",
              "ground",
              "estimation",
              "thermal",
              "trajectory",
              "hil",
            ]) +
            area(
              "config",
              "Runner settings · JSON ({} uses defaults)",
              '{"mission":"leo","duration":60,"samples":4,"seed":1}',
            ) +
            detail(
              "Study boundary and expected evidence",
              optional("description", "Description") +
                optional("expected_evidence", "Expected evidence") +
                optional("assumptions", "Assumptions") +
                optional("limitations", "Limitations") +
                optional("requirements", "Requirement keys, comma-separated"),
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
            field("tolerance", "Tolerance", "0") +
            optional("units", "Units (kg, Wh, K, s…)") +
            detail(
              "Method, source and assumptions",
              select("method", "Verification method", [
                "analysis",
                "test",
                "demo",
                "inspection",
              ]) +
                select("priority", "Priority", [
                  "medium",
                  "low",
                  "high",
                  "critical",
                ]) +
                select("status", "Status", ["approved", "draft", "retired"]) +
                optional("rationale", "Rationale") +
                optional("source", "Source") +
                optional("assumptions", "Assumptions"),
            ),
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
            field("detection", "Detection difficulty 1–5") +
            detail(
              "Mitigation and ownership",
              optional("mitigations", "Mitigations") +
                optional("owner", "Owner") +
                optional("reviewer", "Reviewer") +
                optional("requirements", "Requirement keys, comma-separated") +
                optional("tests", "Scenario keys, comma-separated") +
                select("review", "Review", ["open", "reviewed", "accepted"]),
            ),
        );
      body =
        body.slice(0, createStart) +
        detail("Create " + kind.slice(0, -1), body.slice(createStart));
    }
    sections.push(
      '<section id="section-' + kind + '">' + card(title, body) + "</section>",
    );
  }
  return (
    '<div class="bar"><a href="#section-scenarios">Scenarios</a><a href="#section-requirements">Requirements</a><a href="#section-hazards">Hazards and FMEA</a></div>' +
    filters() +
    detail(
      "Metric guide",
      "Use native metric units. Unit labels do not convert values. " +
        esc(metrics.join(", ")),
    ) +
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
  await api(root() + "/records/" + d.kind, {
    data: [record],
    revise: true,
    expected_version: Number(d.version),
  });
};
actions.import = async (d, mode) => {
  const data = d.format === "json" ? JSON.parse(d.data) : d.data;
  const result = await api(root() + "/records/" + d.kind, {
    preview: mode === "preview",
    format: d.format,
    data,
    revise: !!d.revise,
  });
  const summary =
    "Created " +
    result.created +
    " · Updated " +
    result.updated +
    " · Skipped " +
    result.skipped +
    " · Errors " +
    result.errors.length;
  if (result.preview) {
    notice("Preview only · " + summary);
    return false;
  }
  return summary;
};
actions.define = async ({ kind, engine, ...data }) => {
  numbers(data, [
    "threshold",
    "tolerance",
    "severity",
    "likelihood",
    "detection",
  ]);
  for (const k of ["requirements", "tests"])
    if (k in data)
      data[k] = data[k]
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
  if (engine) {
    data.config = JSON.parse(data.config);
    data.kind = engine;
  }
  await api(root() + "/records/" + kind, { data: [data], revise: false });
};
actions.baseline = async (d) => {
  await api(root() + "/baselines", d);
};
const reviewLabel = (r) =>
  r?.reviewed_by
    ? status(r.decision) +
      " · Reviewed by " +
      esc(r.reviewed_by) +
      " · " +
      esc(new Date(r.created * 1000).toISOString()) +
      "<p>" +
      esc(r.comment) +
      "</p>"
    : "Pending independent review";
actions.review = async ({ id, ...d }) => {
  await api(root() + "/campaigns/" + id + "/review", d);
  return "Independent decision recorded";
};
pages.Traceability = async () => {
  const x = await api(root() + "/matrix");
  return (
    '<div class="stats">' +
    ["PASS", "FAIL", "REVIEW", "STALE", "UNAVAILABLE", "SKIPPED"]
      .map((k) =>
        card(
          status(k),
          "<b>" + x.rows.filter((r) => r.status === k).length + "</b>",
        ),
      )
      .join("") +
    "</div>" +
    filters() +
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
        esc(r.measured ?? "—") + " " + esc(r.units),
        status(r.status),
        r.run
          ? detail(
              "Run " + esc(r.run.slice(0, 8)),
              copyValue(r.run) +
                "<p>" +
                esc(r.boundary) +
                "</p>" +
                reviewLabel(r.review) +
                r.evidence
                  .map((id) =>
                    role === "viewer"
                      ? esc(id)
                      : link(
                          root() + "/evidence/" + id,
                          "ZIP " + esc(id.slice(0, 8)),
                        ),
                  )
                  .join(""),
            )
          : "No run",
      ]),
    ) +
    card(
      "Review queue",
      "Revalidate " +
        esc(x.revalidate.join(", ") || "—") +
        "<br>Unlinked scenarios " +
        esc(x.orphan_tests.join(", ") || "—") +
        [
          ...new Map(
            x.rows.filter((r) => r.run).map((r) => [r.run, r]),
          ).values(),
        ]
          .map((r) =>
            detail(
              "Gate " + esc(r.gate) + " · " + esc(r.run.slice(0, 8)),
              reviewLabel(r.review) +
                copyValue(r.result_sha256) +
                (r.review.decision === "pending" &&
                (admin() || role === "auditor")
                  ? "<p>A different person must review the frozen result. This decision is final.</p>" +
                    form(
                      "review",
                      "Record decision",
                      hidden("id", r.run) +
                        hidden("result_sha256", r.result_sha256) +
                        select("decision", "Decision", ["reject", "approve"]) +
                        area("comment", "Review comment"),
                    )
                  : ""),
            ),
          )
          .join(""),
    ) +
    card(
      "Risk register",
      "Custom priority number = severity × likelihood × detection difficulty. Each runs from 1 (low) to 5 (high)." +
        table(
          ["Failure mode", "RPN", "Review", "Mitigations"],
          x.hazards.map((h) => [
            esc(h.title),
            esc(h.rpn),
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
    if (
      document.hidden ||
      document.querySelector("form[data-dirty], form[aria-busy]") ||
      document.activeElement?.closest("#view form, #view details")
    )
      return nextPoll();
    render().catch(problem);
  }, 1200);
}
function listJobs(jobs) {
  return table(
    ["Campaign", "State", "Progress", "Gate", "Action"],
    jobs.map((j) => [
      esc(j.name),
      esc(j.state),
      (["running", "queued"].includes(j.state)
        ? "<span data-active></span>"
        : "") +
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
  numbers(d, ["workers", "timeout", "delay", "retries"]);
  if (!cases || cases.split(",").length > 12)
    throw Error("Select 1–12 scenarios.");
  const plan = {
    ...d,
    limits: JSON.parse(limits),
    scenarios: cases.split(",").map((k) => k.trim()),
    baseline: d.baseline === "current" ? "" : d.baseline,
    compare: d.compare === "none" ? "" : d.compare,
  };
  const path = root() + "/campaigns";
  const activeRevision = revision;
  const preview = await api(path + "?preview=true", plan);
  if (activeRevision !== revision) return false;
  if (
    !confirm(
      "Run " +
        preview.scenarios.join(", ") +
        " against snapshot " +
        preview.snapshot_sha256 +
        "?",
    )
  )
    return false;
  const x = await api(
    path + "?expected_snapshot=" + preview.snapshot_sha256,
    plan,
  );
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
            ? "<p>Select tests by key. Choose 1–12 keys. Timeout 0.01–1800 s, delay up to 604800 s, retries 0–2. Limits require a reference run.</p>" +
                form(
                  "start",
                  "Run campaign",
                  field("name", "Campaign key") +
                    "<fieldset><legend>Scenarios</legend>" +
                    cases
                      .map(
                        (c, i) =>
                          '<label><input name="cases" value="' +
                          esc(c.key) +
                          '" type="checkbox" ' +
                          (i < 12 ? "checked" : "") +
                          ">" +
                          esc(c.key + " · " + c.title) +
                          "</label>",
                      )
                      .join("") +
                    "</fieldset>" +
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
        esc(x.state) + " " + esc(x.progress) + "% " + esc(z.error),
      ) + listJobs(jobs)
    );
  return (
    card(
      esc(x.config.plan.name) + " · Gate " + status(z.gate),
      downloads(p, ["json", "csv", "html", "pdf", "junit", "manifest"]) +
        "<p>" +
        esc(
          {
            PASS: "All included criteria passed.",
            FAIL: "A scenario or criterion failed.",
            REVIEW: "Coverage or comparison requires review.",
          }[z.gate],
        ) +
        "</p>" +
        reviewLabel(x.review) +
        "<p>Replay " +
        copyValue(z.reproduce) +
        "</p>Manifest " +
        copyValue(z.manifest_sha256) +
        "<p>Result " +
        copyValue(z.result_sha256) +
        "</p>Snapshot " +
        copyValue(x.config.snapshot_sha256) +
        Object.entries(z.scenarios)
          .map(([k, v]) =>
            card(
              esc(k),
              esc(
                v.boundary || "Legacy run. Inspect frozen inputs before use.",
              ) +
                "<p>" +
                esc(
                  Object.entries(v.metrics)
                    .map(([name, val]) => name + " " + (val ?? "unavailable"))
                    .join(" · "),
                ) +
                "</p>",
            ),
          )
          .join(""),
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
    (role === "viewer"
      ? ""
      : card(
          "Related evidence",
          (await api(root() + "/evidence"))
            .filter((i) => i.job === x.id)
            .map(
              (i) =>
                link(root() + "/evidence/" + i.id, "Download ZIP") +
                " " +
                copyValue(i.sha256),
            )
            .join("") || "No package yet. Open Evidence to build one.",
        )) +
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
        copyValue(i.job),
        copyValue(i.sha256),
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
      "Unsigned bundles provide checksums only. A signature alone does not establish issuer trust. Independently pin the public key. Packages capture review status at creation." +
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
  if (d.zip.size > 8388608) throw Error("ZIP rejected. Maximum size is 8 MiB.");
  const x = await api("verify", d.zip);
  return (
    "Integrity verified · " +
    x.signature +
    " · " +
    x.sha256 +
    " · Validation " +
    JSON.stringify(x.validation_counts) +
    " · Runtime match " +
    x.validation_runtime_matches +
    " · Review " +
    (x.review?.decision || "unrecorded")
  );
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
      "Local software bench only — no hardware",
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
          '<div class="stats">' +
            [
              ["Cycles", obs.cycles],
              ["Lost", obs.loss],
              ["Rejected duplicates", obs.duplicates_rejected],
              ["Watchdog activations", obs.watchdog],
              ["Invalid", obs.errors],
            ]
              .map(([k, v]) => card(k, "<b>" + esc(v ?? "—") + "</b>"))
              .join("") +
            "</div>" +
            (obs.watchdog
              ? ' <strong class="FAIL">Command timeout · zero torque applied</strong>'
              : "") +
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
  numbers(config, ["cycles", "dt", "timeout", "loss", "duplicate"]);
  const activeRoot = root();
  const key = "ADCS-" + Date.now();
  await api(activeRoot + "/records/scenarios", {
    data: [{ key, title: "Attitude self-check", kind: "sil", config }],
  });
  selected = (
    await api(activeRoot + "/campaigns", {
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
