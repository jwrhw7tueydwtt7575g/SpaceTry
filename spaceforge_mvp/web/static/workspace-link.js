fetch("/api/enterprise/status")
  .then((r) => r.json())
  .then((s) => {
    document.querySelector("#workspaceLink").hidden = !s.enabled;
  })
  .catch(() => {});
