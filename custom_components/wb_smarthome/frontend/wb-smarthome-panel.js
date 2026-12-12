// WB Smarthome: overview of all devices of the integration (sidebar page).
// Plain web component, styled with the theme variables of Home Assistant.
// Displays (Tegulo) get a layout editor (wb-display-editor.js) as a second view.

import "./wb-display-editor.js";

const TEXTS = {
  en: {
    title: "WB Smarthome", empty: "No devices yet. Add one under Settings → Devices & services.",
    connected: "Connected", sleeping: "Sleeping", unavailable: "Unavailable", not_loaded: "Not loaded",
    battery: "Battery", firmware: "Firmware", address: "Address", wakeup: "Wake-up", always_on: "always on",
    last_seen: "Last seen", hub: "Hub connection", yes: "yes", no: "no", queued: "Waiting for the next wake-up",
    discard: "Discard", web_ui: "Web UI", device_page: "Device", status: "Status", restart: "Restart",
    reload: "Reload", settings: "Settings", layout: "Edit layout", confirm_restart: "Restart {0}?", uptime: "Uptime", heap: "Free heap", wifi: "Wi-Fi",
    reset: "Last reset", entities: "Entities", never: "never", ago: "{0} ago", error: "Error: ",
    restart_sleeping: "Asleep: restart is possible while the device is awake",
    update: "Firmware update", update_available: "{0} available", update_queued: "at the next wake-up",
    update_downloading: "downloading {0} %", update_done: "installed, restarting", update_failed: "failed: {0}",
  },
  de: {
    title: "WB Smarthome", empty: "Noch keine Geräte. Unter Einstellungen → Geräte & Dienste hinzufügen.",
    connected: "Verbunden", sleeping: "Schläft", unavailable: "Nicht verfügbar", not_loaded: "Nicht geladen",
    battery: "Batterie", firmware: "Firmware", address: "Adresse", wakeup: "Aufwachen", always_on: "immer an",
    last_seen: "Zuletzt gesehen", hub: "Hub-Verbindung", yes: "ja", no: "nein", queued: "Wartet auf das nächste Aufwachen",
    discard: "Verwerfen", web_ui: "Weboberfläche", device_page: "Gerät", status: "Status", restart: "Neu starten",
    reload: "Neu laden", settings: "Einstellungen", layout: "Layout bearbeiten", confirm_restart: "{0} neu starten?", uptime: "Laufzeit", heap: "Freier Speicher", wifi: "WLAN",
    reset: "Letzter Reset", entities: "Entities", never: "nie", ago: "vor {0}", error: "Fehler: ",
    restart_sleeping: "Schläft: Neustart ist möglich, solange das Gerät wach ist",
    update: "Firmware-Update", update_available: "{0} verfügbar", update_queued: "beim nächsten Aufwachen",
    update_downloading: "lädt {0} %", update_done: "installiert, startet neu", update_failed: "fehlgeschlagen: {0}",
  },
};

function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  return `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h`;
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

class WbSmarthomePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._devices = [];
    this._status = {};
    this._error = "";
    this._timer = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (this._menu) {
      this._menu.hass = hass;
    }
    if (this._editor) {
      this._editor.hass = hass;
    }
    if (first) {
      this._render();
      this._refresh();
    }
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  connectedCallback() {
    this._timer = setInterval(() => { if (!this._editor) this._refresh(); }, 5000);
  }

  _openEditor(entryId, name) {
    const editor = document.createElement("wb-display-editor");
    editor.hass = this._hass;
    editor.entryId = entryId;
    editor.name = name;
    editor.addEventListener("close", () => {
      this._editor = null;
      this._render();
      this._refresh();
    });
    this._editor = editor;
    this._menu = null;
    this.shadowRoot.replaceChildren(editor);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  _t(key, arg) {
    const lang = (this._hass?.language || "en").startsWith("de") ? "de" : "en";
    return (TEXTS[lang][key] ?? TEXTS.en[key] ?? key).replace("{0}", arg ?? "");
  }

  async _refresh() {
    if (!this._hass) return;
    try {
      const result = await this._hass.callWS({ type: "wb_smarthome/devices" });
      this._devices = result.devices;
      this._error = "";
    } catch (err) {
      this._error = err.message || String(err);
    }
    this._renderDevices();
  }

  async _action(type, entryId) {
    try {
      await this._hass.callWS({ type, entry_id: entryId });
    } catch (err) {
      this._error = err.message || String(err);
    }
    this._refresh();
  }

  async _toggleStatus(entryId) {
    if (this._status[entryId]) {
      delete this._status[entryId];
      this._renderDevices();
      return;
    }
    try {
      this._status[entryId] = await this._hass.callWS({ type: "wb_smarthome/device_status", entry_id: entryId });
    } catch (err) {
      this._status[entryId] = { error: err.message || String(err) };
    }
    this._renderDevices();
  }

  _navigate(path) {
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed"));
  }

  _render() {
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; background: var(--primary-background-color); min-height: 100vh; color: var(--primary-text-color); }
        .toolbar { display: flex; align-items: center; height: var(--header-height, 56px); padding: 0 12px; gap: 8px;
          background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff);
          font-size: 20px; }
        .content { padding: 16px; max-width: 1200px; margin: 0 auto; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
        .card { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, 12px);
          box-shadow: var(--ha-card-box-shadow, none); border: 1px solid var(--divider-color); padding: 16px; }
        .head { display: flex; justify-content: space-between; gap: 8px; align-items: flex-start; }
        .name { font-size: 16px; font-weight: 500; }
        .model { color: var(--secondary-text-color); font-size: 13px; }
        .chip { border-radius: 12px; padding: 2px 10px; font-size: 12px; white-space: nowrap; color: #fff; }
        .chip.connected { background: var(--success-color, #43a047); }
        .chip.sleeping { background: var(--info-color, #039be5); }
        .chip.unavailable, .chip.not_loaded { background: var(--error-color, #db4437); }
        table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 14px; }
        td { padding: 4px 0; vertical-align: top; } td:first-child { color: var(--secondary-text-color); width: 45%; }
        .queue { margin-top: 10px; padding: 8px; border-radius: 8px; background: var(--secondary-background-color); font-size: 13px; }
        .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
        button, a.button { font: inherit; font-size: 14px; border: 1px solid var(--divider-color); border-radius: 18px;
          background: none; color: var(--primary-color); padding: 6px 14px; cursor: pointer; text-decoration: none; }
        button:disabled { opacity: .45; cursor: default; }
        .error { color: var(--error-color); margin-bottom: 12px; }
        .empty { color: var(--secondary-text-color); }
        .status { margin-top: 8px; font-size: 13px; }
      </style>
      <div class="toolbar"><span id="menu"></span><span>${esc(this._t("title"))}</span></div>
      <div class="content"><div id="error" class="error"></div><div id="devices" class="grid"></div></div>`;
    const menu = document.createElement("ha-menu-button");
    menu.hass = this._hass;
    menu.narrow = this._narrow;
    this.shadowRoot.getElementById("menu").append(menu);
    this._menu = menu;
  }

  _state(d) {
    if (d.state !== "loaded") return "not_loaded";
    if (d.connected) return "connected";
    if (d.available && d.sleep > 0) return "sleeping";
    return d.available ? "connected" : "unavailable";
  }

  _updateRow(d) {
    const u = d.update;
    if (u && u.state === "queued") return [this._t("update"), this._t("update_queued")];
    if (u && u.state === "downloading") return [this._t("update"), this._t("update_downloading", u.progress ?? 0)];
    if (u && u.state === "done") return [this._t("update"), this._t("update_done")];
    if (u && u.state === "failed") return [this._t("update"), this._t("update_failed", u.error || "")];
    if (d.firmware_latest && d.firmware_latest !== d.sw_version) return [this._t("update"), this._t("update_available", d.firmware_latest)];
    return null;
  }

  _renderDevices() {
    const box = this.shadowRoot.getElementById("devices");
    if (!box) return;
    this.shadowRoot.getElementById("error").textContent = this._error ? this._t("error") + this._error : "";
    if (!this._devices.length) {
      box.innerHTML = `<p class="empty">${esc(this._t("empty"))}</p>`;
      return;
    }
    const now = Date.now() / 1000;
    box.innerHTML = this._devices.map((d) => {
      const state = this._state(d);
      const rows = [
        d.battery != null ? [this._t("battery"), `${d.battery} %`] : null,
        [this._t("firmware"), d.sw_version || "–"],
        [this._t("address"), `${d.host}${d.port && d.port !== 80 ? ":" + d.port : ""}`],
        d.sleep != null ? [this._t("wakeup"), d.sleep > 0 ? duration(d.sleep) : this._t("always_on")] : null,
        d.last_seen ? [this._t("last_seen"), this._t("ago", duration(now - d.last_seen))] : null,
        d.sleep > 0 ? [this._t("hub"), this._t(d.hub ? "yes" : "no")] : null,
        d.entities != null ? [this._t("entities"), d.entities] : null,
        this._updateRow(d),
      ].filter(Boolean);
      const queue = (d.queued || []).length
        ? `<div class="queue">${esc(this._t("queued"))}:<br>${d.queued.map((q) =>
            `${esc(q.entity)}${q.channel ? "/" + esc(q.channel) : ""} = ${esc(q.value)}`).join("<br>")}
           <div class="actions"><button data-act="clear" data-entry="${d.entry_id}">${esc(this._t("discard"))}</button></div></div>`
        : "";
      const st = this._status[d.entry_id];
      const status = st
        ? `<div class="status">${st.error ? esc(st.error) : `<table>
             <tr><td>${esc(this._t("uptime"))}</td><td>${duration(st.uptime)}</td></tr>
             <tr><td>${esc(this._t("heap"))}</td><td>${Math.round(st.free_heap / 1024)} kB</td></tr>
             <tr><td>${esc(this._t("wifi"))}</td><td>${esc(st.wifi?.ssid || "–")} ${st.wifi?.rssi != null ? st.wifi.rssi + " dBm" : ""}</td></tr>
             <tr><td>${esc(this._t("reset"))}</td><td>${esc(st.reset_reason)}</td></tr>
             <tr><td>IDF</td><td>${esc(st.firmware?.idf)}</td></tr></table>`}</div>`
        : "";
      const canTalk = d.connected;
      return `<div class="card">
        <div class="head"><div><div class="name">${esc(d.name || d.title)}</div>
          <div class="model">${esc([d.manufacturer, d.model].filter(Boolean).join(" · "))}</div></div>
          <span class="chip ${state}">${esc(this._t(state))}</span></div>
        <table>${rows.map((r) => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td></tr>`).join("")}</table>
        ${queue}${status}
        <div class="actions">
          ${/^https?:\/\//i.test(d.web_ui || "") ? `<a class="button" href="${esc(d.web_ui)}" target="_blank" rel="noopener">${esc(this._t("web_ui"))}</a>` : ""}
          ${d.device_id ? `<button data-act="device" data-device="${d.device_id}">${esc(this._t("device_page"))}</button>` : ""}
          <button data-act="status" data-entry="${d.entry_id}" ${canTalk ? "" : "disabled"}>${esc(this._t("status"))}</button>
          <button data-act="restart" data-entry="${d.entry_id}" data-name="${esc(d.name || d.title)}" ${canTalk ? "" : "disabled"}
            title="${canTalk ? "" : esc(this._t("restart_sleeping"))}">${esc(this._t("restart"))}</button>
          ${d.display ? `<button data-act="layout" data-entry="${d.entry_id}" data-name="${esc(d.name || d.title)}">${esc(this._t("layout"))}</button>` : ""}
          <button data-act="settings" data-entry="${d.entry_id}">${esc(this._t("settings"))}</button>
          <button data-act="reload" data-entry="${d.entry_id}">${esc(this._t("reload"))}</button>
        </div></div>`;
    }).join("");
    box.querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => {
      const entry = b.dataset.entry;
      switch (b.dataset.act) {
        case "device": this._navigate(`/config/devices/device/${b.dataset.device}`); break;
        case "status": this._toggleStatus(entry); break;
        case "restart": if (confirm(this._t("confirm_restart", b.dataset.name))) this._action("wb_smarthome/reboot", entry); break;
        case "reload": this._action("wb_smarthome/reload", entry); break;
        case "settings": this._navigate(`/config/integrations/integration/wb_smarthome#config_entry=${entry}`); break;
        case "layout": this._openEditor(entry, b.dataset.name); break;
        case "clear": this._action("wb_smarthome/clear_queue", entry); break;
      }
    }));
  }
}

customElements.define("wb-smarthome-panel", WbSmarthomePanel);
