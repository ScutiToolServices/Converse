/* Converse tool-server page: the admin API for MCP tool servers.
 * Real calls only, no example data. Server text goes into text nodes, never HTML. */
"use strict";

const $ = (id) => document.getElementById(id);

/* The admin password lives in this tab only, never stored. */
let adminPassword = "";

/* ---- Errors and status ---- */

function showError(message) {
  const box = $("global-error");
  box.textContent = message;      // textContent only: server text is never HTML
  box.hidden = false;
}

function clearError() {
  const box = $("global-error");
  box.textContent = "";
  box.hidden = true;
}

/** One status line per concern; kind is "", "ok" or "bad". Only for elements with the .result class. */
function setStatus(id, text, kind = "") {
  const el = $(id);
  el.textContent = text;
  el.className = "result" + (kind ? " " + kind : " muted");
}

/* ---- Admin API ----
 * GET    /admin/tool-servers          -> {"servers": [...]}
 * PUT    /admin/tool-servers/{name}   -> the same listing (add or change)
 * DELETE /admin/tool-servers/{name}   -> the same listing
 * The admin password rides in X-Admin-Password. A token is never sent back to us. */

async function adminApi(path, { method = "GET", body } = {}) {
  const headers = { "X-Admin-Password": adminPassword };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new Error("Could not reach the Converse service. Check the address and try again.");
  }
  let data = null;
  try { data = await response.json(); } catch { data = null; }
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) {
      throw new Error("The admin password is missing or wrong.");
    }
    const message = data && typeof data.message === "string" && data.message
      ? data.message
      : `Request failed (${response.status}).`;
    throw new Error(message);
  }
  if (!data || typeof data !== "object" || !Array.isArray(data.servers)) {
    throw new Error("The service reply was not readable.");
  }
  return data;
}

/* ---- Listing ---- */

let servers = [];
let listingVersion = 0;    // bumped at every call; late replies are dropped

function renderServers() {
  const list = $("servers-list");
  const empty = $("servers-empty");
  list.replaceChildren();
  empty.hidden = servers.length > 0;
  for (const server of servers) {
    const item = document.createElement("li");

    const head = document.createElement("div");
    head.className = "server-head";
    const name = document.createElement("span");
    name.className = "server-name";
    name.textContent = server.name;                 // server text via textContent only
    head.append(name);
    item.append(head);

    const url = document.createElement("span");
    url.className = "server-url";
    url.textContent = server.url;
    item.append(url);

    if (server.error) {
      const error = document.createElement("span");
      error.className = "server-error";
      error.textContent = server.error;
      item.append(error);
    }

    const toolsBox = document.createElement("div");
    toolsBox.className = "server-tools";
    const tools = Array.isArray(server.tools) ? server.tools : [];
    const enabled = Array.isArray(server.enabled) ? server.enabled : [];
    if (tools.length) {
      for (const tool of tools) {
        const label = document.createElement("label");
        const check = document.createElement("input");
        check.type = "checkbox";
        check.checked = enabled.includes(tool.name);
        check.dataset.server = server.name;
        check.dataset.tool = tool.name;
        check.addEventListener("change", () => setEnabled(server.name, tool.name, check.checked, check));
        const text = document.createElement("span");
        text.textContent = tool.description || tool.name;
        label.title = tool.description ? tool.name : "";
        label.append(check, text);
        toolsBox.append(label);
      }
      const count = document.createElement("span");
      count.className = "tool-count";
      const ticked = tools.filter((tool) => enabled.includes(tool.name)).length;
      count.textContent = `${ticked} of ${tools.length} ticked`;
      toolsBox.append(count);
    } else {
      const none = document.createElement("span");
      none.className = "muted";
      none.textContent = server.error ? "No tools: the server could not be reached." : "No tools listed yet. Refresh to ask again.";
      toolsBox.append(none);
    }
    item.append(toolsBox);

    const del = document.createElement("button");
    del.type = "button";
    del.className = "small danger";
    del.textContent = "Delete";
    del.setAttribute("aria-label", `Delete tool server ${server.name}`);
    del.addEventListener("click", () => openDeleteDialog(server.name));
    item.append(del);

    list.append(item);
  }
}

/** Apply the listing from any admin reply; keep keyboard focus on the same tick box. */
function applyListing(data) {
  const active = document.activeElement;
  const key = active instanceof HTMLInputElement && active.type === "checkbox"
    ? `${active.dataset.server}\u0000${active.dataset.tool}`
    : null;
  servers = data.servers;
  renderServers();
  if (key) {
    const again = [...document.querySelectorAll('#servers-list input[type=checkbox]')]
      .find((check) => `${check.dataset.server}\u0000${check.dataset.tool}` === key);
    again?.focus();
  }
}

/* ---- Change one server (tick boxes) ---- */

let putChain = Promise.resolve();   // serializes PUT calls: the listing of one must not clobber another

async function setEnabled(serverName, toolName, checked, checkbox) {
  const run = putChain.then(() => applyEnabled(serverName, toolName, checked, checkbox), () => applyEnabled(serverName, toolName, checked, checkbox));
  putChain = run.then(() => {}, () => {});
  await run;
}

async function applyEnabled(serverName, toolName, checked, checkbox) {
  const version = ++listingVersion;
  checkbox.disabled = true;
  // Read the current listing, not the clicked row's snapshot: an earlier queued
  // PUT may have changed this server's ticks while this call waited.
  const server = servers.find((s) => s.name === serverName);
  const current = server && Array.isArray(server.enabled) ? server.enabled : [];
  const enabled = checked
    ? [...new Set([...current, toolName])]
    : current.filter((name) => name !== toolName);
  try {
    const data = await adminApi(`admin/tool-servers/${encodeURIComponent(serverName)}`, {
      method: "PUT",
      body: { url: server ? server.url : "", token: null, enabled },   // token null keeps the saved one
    });
    if (version !== listingVersion) return;
    applyListing(data);
    clearError();
  } catch (error) {
    if (version !== listingVersion) return;
    checkbox.checked = !checked;   // put the tick back: the change did not happen
    showError(error.message);
  } finally {
    checkbox.disabled = false;
  }
}

/* ---- Refresh ---- */

async function refreshServers() {
  const version = ++listingVersion;
  const button = $("refresh-btn");
  button.classList.add("busy");
  button.disabled = true;
  setStatus("servers-status", "Loading tool servers…");
  try {
    const data = await adminApi("admin/tool-servers");
    if (version !== listingVersion) return;
    applyListing(data);
    setStatus("servers-status", "");
    clearError();
  } catch (error) {
    if (version !== listingVersion) return;
    setStatus("servers-status", "", "bad");
    showError(error.message);
    $("servers-empty").hidden = false;
  } finally {
    if (version === listingVersion) {
      button.classList.remove("busy");
      button.disabled = false;
    }
  }
}

/* ---- Add a server (PUT with the form values) ---- */

async function addServer(event) {
  event.preventDefault();
  const button = $("add-btn");
  if (button.disabled) return;
  clearError();
  const name = $("server-name").value.trim();
  const url = $("server-url").value.trim();
  if (!name || !url) {
    setStatus("add-status", "Give the server a name and a URL.", "bad");
    return;
  }
  button.classList.add("busy");
  button.disabled = true;
  setStatus("add-status", "Adding the server…");
  try {
    const token = $("server-token").value;
    // token null keeps a saved token; here the form value wins, empty means none
    const body = { url, token: token || null, enabled: [] };
    const data = await adminApi(`admin/tool-servers/${encodeURIComponent(name)}`, { method: "PUT", body });
    applyListing(data);
    $("add-form").reset();
    setStatus("add-status", `Added ${name}. Tick the tools to allow.`, "ok");
    $("refresh-btn").focus();
  } catch (error) {
    setStatus("add-status", error.message, "bad");
  } finally {
    button.classList.remove("busy");
    button.disabled = false;
  }
}

/* ---- Delete (dialog opens with focus on Cancel) ---- */

let deleteName = "";

function openDeleteDialog(name) {
  deleteName = name;
  $("delete-text").textContent =
    `Delete the tool server “${name}”? Its ticked tools no longer reach conversations. This cannot be undone.`;
  $("delete-dialog").showModal();
}

$("delete-cancel").addEventListener("click", () => $("delete-dialog").close());
$("delete-dialog").addEventListener("cancel", (event) => {
  if ($("delete-confirm").disabled) event.preventDefault();
});
$("delete-confirm").addEventListener("click", async () => {
  const button = $("delete-confirm");
  const name = deleteName;
  const version = ++listingVersion;
  button.disabled = true;
  $("delete-cancel").disabled = true;
  setStatus("servers-status", `Deleting ${name}…`);
  try {
    const data = await adminApi(`admin/tool-servers/${encodeURIComponent(name)}`, { method: "DELETE" });
    if (version !== listingVersion) return;
    applyListing(data);
    $("delete-dialog").close();
    $("refresh-btn").focus();
    setStatus("servers-status", `Deleted ${name}.`, "ok");
  } catch (error) {
    if (version !== listingVersion) return;
    $("delete-dialog").close();
    setStatus("servers-status", error.message, "bad");
  } finally {
    button.disabled = false;
    $("delete-cancel").disabled = false;
    deleteName = "";
  }
});

/* ---- Wire up ---- */

$("admin-password").addEventListener("input", (event) => {
  adminPassword = event.target.value;
});
$("admin-password").addEventListener("change", refreshServers);
$("refresh-btn").addEventListener("click", refreshServers);
$("add-form").addEventListener("submit", addServer);

/* A password from before this load does nothing: the listing waits for one. */
