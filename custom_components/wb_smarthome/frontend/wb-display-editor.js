// Layout editor of a display (Tegulo): pages as a grid, widgets placed by dragging, their data
// sources picked from the entities of Home Assistant. Plain web component, opened from the
// overview page (wb-smarthome-panel.js); talks over wb_smarthome/display_get and display_save.
//
// The layout belongs to the device. The editor only changes the Home Assistant sources
// ("source.homeassistant"); sources of other systems (openHAB) stay as they are.

const SOURCE = "homeassistant";
const ID_LEN = 23;
// Text lengths of the device in bytes (UTF-8): page title and label, static text
const TITLE_BYTES = 39;
const TEXT_BYTES = 63;

const TEXTS = {
  en: {
    back: "Back", title: "Display layout", save: "Save", saving: "Saving…", saved: "Saved on the device",
    discard: "Discard changes", unsaved: "Unsaved changes", add_page: "Page", page_title: "Title", grid: "Grid",
    nav: "In the app bar", home: "Home page", delete_page: "Delete page", confirm_delete_page: "Delete the page {0} with its widgets?",
    add_hint: "Click a free cell to add a widget, drag widgets to move them, drag the corner to resize.",
    none_selected: "Select a widget or click a free cell.", type: "Type", label: "Label", icon: "Icon",
    icon_hint: "mdi:… like in Home Assistant, empty: by type", action: "On tap", target_page: "Page",
    text: "Fixed text", text_hint: "empty: the value of the source", source: "Data source", one_entity: "One entity",
    per_field: "One entity per field", entity: "Entity", other_sources: "Other systems", delete: "Delete widget",
    duplicate: "Duplicate", overlap: "The place is taken by another widget.", outside: "Widgets would be outside the grid: move or shrink them first.",
    changed: "The layout on the device was changed in the meantime (e.g. in openHAB). Discard your changes to load it again.", error: "Error: ",
    loading: "Loading the layout from the device…", controls: "Controls", no_action: "nothing", toggle: "toggle",
    press: "start (scene, script, button)", page: "open a page", position: "Position", size: "Size",
    max_widgets: "At most {0} widgets on a page.", max_pages: "At most {0} pages.",
    types: { clock: "Clock", tile: "Tile", sensor: "Value", text: "Text", button: "Button", light: "Light",
      switch: "Switch", thermostat: "Thermostat", climate: "Room climate", cover: "Cover", weather: "Weather",
      energy: "Energy", media: "Media player", car: "Car" },
  },
  de: {
    back: "Zurück", title: "Display-Layout", save: "Speichern", saving: "Speichert…", saved: "Auf dem Gerät gespeichert",
    discard: "Änderungen verwerfen", unsaved: "Nicht gespeichert", add_page: "Seite", page_title: "Titel", grid: "Raster",
    nav: "In der App-Leiste", home: "Startseite", delete_page: "Seite löschen", confirm_delete_page: "Seite {0} mit ihren Widgets löschen?",
    add_hint: "Freie Zelle anklicken fügt ein Widget hinzu, Widgets ziehen verschiebt sie, die Ecke ziehen ändert die Größe.",
    none_selected: "Widget auswählen oder eine freie Zelle anklicken.", type: "Typ", label: "Beschriftung", icon: "Icon",
    icon_hint: "mdi:… wie in Home Assistant, leer: nach Typ", action: "Beim Antippen", target_page: "Seite",
    text: "Fester Text", text_hint: "leer: der Wert der Quelle", source: "Datenquelle", one_entity: "Eine Entität",
    per_field: "Eine Entität pro Feld", entity: "Entität", other_sources: "Andere Systeme", delete: "Widget löschen",
    duplicate: "Duplizieren", overlap: "Der Platz ist von einem anderen Widget belegt.", outside: "Widgets lägen außerhalb des Rasters: zuerst verschieben oder verkleinern.",
    changed: "Das Layout auf dem Gerät wurde inzwischen geändert (z. B. in openHAB). Änderungen verwerfen, um es neu zu laden.", error: "Fehler: ",
    loading: "Layout wird vom Gerät geladen…", controls: "Bedienung", no_action: "nichts", toggle: "umschalten",
    press: "starten (Szene, Skript, Taste)", page: "Seite öffnen", position: "Position", size: "Größe",
    max_widgets: "Höchstens {0} Widgets pro Seite.", max_pages: "Höchstens {0} Seiten.",
    types: { clock: "Uhr", tile: "Kachel", sensor: "Wert", text: "Text", button: "Taste", light: "Licht",
      switch: "Schalter", thermostat: "Thermostat", climate: "Raumklima", cover: "Rollladen", weather: "Wetter",
      energy: "Energie", media: "Mediaplayer", car: "Auto" },
  },
};

// Field names shown in the editor
const FIELD_NAMES = {
  de: { state: "Zustand", brightness: "Helligkeit", color: "Farbe", current: "Ist-Temperatur", target: "Soll-Temperatur",
    mode: "Modus", action: "Aktivität", min: "Minimum", max: "Maximum", step: "Schrittweite", modes: "Modi",
    temperature: "Temperatur", humidity: "Luftfeuchte", co2: "CO₂", position: "Position", condition: "Wetterlage",
    wind: "Wind", day1: "Tag 1", day2: "Tag 2", day3: "Tag 3", power: "Leistung", today: "Heute", title: "Titel",
    artist: "Interpret", volume: "Lautstärke", battery: "Akku", range: "Reichweite", charging: "Lädt",
    plugged: "Eingesteckt", location: "Ort" },
};

// Domains that fit a widget type, for the entity list
const TYPE_DOMAINS = {
  light: ["light"], switch: ["switch", "input_boolean", "fan", "light", "siren"], thermostat: ["climate", "water_heater"],
  cover: ["cover"], weather: ["weather"], media: ["media_player"], button: ["scene", "script", "button", "input_button", "automation"],
};

const META_FIELDS = ["min", "max", "step", "modes"];

// Controls of the predefined widgets in words
const CONTROL_NAMES = {
  de: { toggle: "an/aus", set: "Regler", color: "Farbe", mode: "Modus", up: "auf", stop: "stopp", down: "ab",
    previous: "zurück", play_pause: "Play/Pause", next: "weiter" },
  en: { toggle: "on/off", set: "slider", color: "colour", mode: "mode", up: "up", stop: "stop", down: "down",
    previous: "previous", play_pause: "play/pause", next: "next" },
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

// @text cut to at most @limit bytes of UTF-8 (the device stores bytes), at a character boundary
function clipBytes(text, limit) {
  const encoder = new TextEncoder();
  if (encoder.encode(text).length <= limit) return text;
  let out = "";
  for (const ch of text) {
    if (encoder.encode(out + ch).length > limit) break;
    out += ch;
  }
  return out;
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

class WbDisplayEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._layout = null;
    this._page = 0;
    this._selected = null; // widget id
    this._dirty = false;
    this._message = "";
    this._error = "";
    this._drag = null;
    this._fieldMode = new Set(); // widgets edited with one entity per field (also while still empty)
    this._new = new Set();       // widgets added since the last save: their id follows the type
  }

  set hass(hass) {
    this._hass = hass;
  }

  set entryId(id) {
    this._entryId = id;
  }

  set name(name) {
    this._name = name;
  }

  connectedCallback() {
    this._render();
    this.load();
  }

  _lang() {
    return (this._hass?.language || "en").startsWith("de") ? "de" : "en";
  }

  _t(key, arg) {
    const text = TEXTS[this._lang()][key] ?? TEXTS.en[key] ?? key;
    return typeof text === "string" ? text.replace("{0}", arg ?? "") : text;
  }

  _typeName(type) {
    return (TEXTS[this._lang()].types[type] ?? TEXTS.en.types[type] ?? type);
  }

  _fieldName(field) {
    return FIELD_NAMES[this._lang()]?.[field] ?? field;
  }

  async load() {
    this._error = "";
    this._layout = null;
    this._render();
    try {
      const result = await this._hass.callWS({ type: "wb_smarthome/display_get", entry_id: this._entryId });
      this._layout = clone(result.layout?.pages ? result.layout : { pages: [{ id: "home", title: "", widgets: [] }] });
      this._version = result.version ?? 0;
      this._catalog = result.widgets;
      this._actions = result.actions;
      this._info = result.info || {};
      this._dirty = false;
      this._page = Math.min(this._page, this._layout.pages.length - 1);
    } catch (err) {
      this._error = err.message || String(err);
    }
    this._render();
  }

  // ---- Model helpers ------------------------------------------------------------------------------
  get _pages() {
    return this._layout.pages;
  }

  get _current() {
    return this._pages[this._page];
  }

  _grid(page) {
    return { cols: page.grid?.cols ?? 4, rows: page.grid?.rows ?? 3 };
  }

  _allWidgets() {
    return this._pages.flatMap((p) => p.widgets || []);
  }

  _widget(id) {
    return (this._current.widgets || []).find((w) => w.id === id) || null;
  }

  _box(w) {
    return { col: w.col ?? 0, row: w.row ?? 0, cs: w.col_span ?? 1, rs: w.row_span ?? 1 };
  }

  _free(box, ignore) {
    const { cols, rows } = this._grid(this._current);
    if (box.col < 0 || box.row < 0 || box.col + box.cs > cols || box.row + box.rs > rows) return false;
    return !(this._current.widgets || []).some((w) => {
      if (w.id === ignore) return false;
      const b = this._box(w);
      return box.col < b.col + b.cs && b.col < box.col + box.cs && box.row < b.row + b.rs && b.row < box.row + box.rs;
    });
  }

  _uniqueId(base, taken) {
    const used = new Set(taken ?? this._allWidgets().map((w) => w.id));
    const clean = (base || "w").toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "").slice(0, ID_LEN - 3) || "w";
    let id = clean;
    for (let n = 2; used.has(id); n++) id = `${clean}_${n}`;
    return id;
  }

  _changed() {
    this._dirty = true;
    this._message = "";
    this._render();
  }

  _source(w) {
    return w.source?.[SOURCE];
  }

  _setSource(w, value) {
    const others = Object.fromEntries(Object.entries(w.source || {}).filter(([k]) => k !== SOURCE));
    const empty = value == null || value === "" || (typeof value === "object" && !Object.keys(value).length);
    w.source = empty ? others : { ...others, [SOURCE]: value };
    if (!Object.keys(w.source).length) delete w.source;
  }

  _hasControls(type) {
    return (this._catalog?.[type]?.controls || []).length > 0;
  }

  // ---- Actions ------------------------------------------------------------------------------------
  _addWidget(col, row) {
    const page = this._current;
    page.widgets = page.widgets || [];
    const max = this._info.max_widgets_per_page ?? 24;
    if (page.widgets.length >= max) {
      this._error = this._t("max_widgets", max);
      this._render();
      return;
    }
    const w = { id: this._uniqueId("tile"), type: "tile", label: "", col, row };
    page.widgets.push(w);
    this._new.add(w.id);
    this._selected = w.id;
    this._error = "";
    this._changed();
  }

  _addPage() {
    const max = this._info.max_pages ?? 16;
    if (this._pages.length >= max) {
      this._error = this._t("max_pages", max);
      this._render();
      return;
    }
    const ids = new Set(this._pages.map((p) => p.id));
    let n = this._pages.length + 1;
    while (ids.has(`page_${n}`)) n++;
    this._pages.push({ id: `page_${n}`, title: `${this._lang() === "de" ? "Seite" : "Page"} ${n}`, grid: { cols: 4, rows: 3 }, widgets: [] });
    this._page = this._pages.length - 1;
    this._selected = null;
    this._changed();
  }

  _deletePage() {
    if (this._pages.length < 2) return;
    const page = this._current;
    if (!confirm(this._t("confirm_delete_page", page.title || page.id))) return;
    this._pages.splice(this._page, 1);
    for (const w of this._allWidgets()) {
      if (w.action === "page" && w.target_page === page.id) {
        delete w.action;
        delete w.target_page;
      }
    }
    if (this._layout.home === page.id) this._layout.home = this._pages[0].id;
    this._page = Math.max(0, this._page - 1);
    this._selected = null;
    this._changed();
  }

  _deleteWidget() {
    const page = this._current;
    page.widgets = (page.widgets || []).filter((w) => w.id !== this._selected);
    this._selected = null;
    this._changed();
  }

  _duplicate() {
    const w = this._widget(this._selected);
    if (!w) return;
    const { cols, rows } = this._grid(this._current);
    const b = this._box(w);
    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < cols; col++) {
        if (this._free({ col, row, cs: b.cs, rs: b.rs })) {
          const copy = { ...clone(w), id: this._uniqueId(w.id), col, row };
          this._current.widgets.push(copy);
          this._selected = copy.id;
          this._changed();
          return;
        }
      }
    }
    this._error = this._t("overlap");
    this._render();
  }

  async _save() {
    this._error = "";
    this._message = this._t("saving");
    this._render();
    try {
      const result = await this._hass.callWS({ type: "wb_smarthome/display_save", entry_id: this._entryId,
        layout: this._layout, version: this._version ?? 0 });
      this._layout = clone(result.layout);
      this._version = result.version ?? 0;
      this._dirty = false;
      this._new.clear();
      this._message = this._t("saved");
    } catch (err) {
      this._message = "";
      this._error = err.code === "layout_changed" ? this._t("changed") : err.message || String(err);
    }
    this._render();
  }

  // ---- Rendering ----------------------------------------------------------------------------------
  _render() {
    const root = this.shadowRoot;
    root.innerHTML = `<style>${STYLE}</style>
      <div class="toolbar">
        <button class="icon" id="back" title="${esc(this._t("back"))}">←</button>
        <span class="title">${esc(this._t("title"))}${this._name ? ": " + esc(this._name) : ""}</span>
        <span class="spacer"></span>
        ${this._dirty ? `<span class="dirty">${esc(this._t("unsaved"))}</span>
          <button id="discard">${esc(this._t("discard"))}</button>` : ""}
        <button class="primary" id="save" ${this._layout && this._dirty ? "" : "disabled"}>${esc(this._t("save"))}</button>
      </div>
      <div class="content">
        ${this._error ? `<div class="error">${esc(this._t("error") + this._error)}</div>` : ""}
        ${this._message ? `<div class="message">${esc(this._message)}</div>` : ""}
        ${this._layout ? this._renderEditor() : `<p class="hint">${this._error ? "" : esc(this._t("loading"))}</p>`}
      </div>`;
    root.getElementById("back").onclick = () => this.dispatchEvent(new CustomEvent("close"));
    root.getElementById("save").onclick = () => this._save();
    const discard = root.getElementById("discard");
    if (discard) discard.onclick = () => this.load();
    if (this._layout) this._bind();
  }

  _renderEditor() {
    const page = this._current;
    const { cols, rows } = this._grid(page);
    const maxGrid = this._info.max_grid ?? 8;
    const options = (n) => Array.from({ length: maxGrid }, (_, i) => `<option ${i + 1 === n ? "selected" : ""}>${i + 1}</option>`).join("");
    const home = this._layout.home ?? this._pages[0].id;
    const tabs = this._pages.map((p, i) => `<button class="tab ${i === this._page ? "active" : ""}" data-page="${i}">
        ${p.id === home ? "⌂ " : ""}${esc(p.title || p.id)}</button>`).join("");
    const ratio = this._info.width && this._info.height ? `${this._info.width} / ${this._info.height}` : "16 / 10";
    const cells = [];
    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < cols; col++) {
        cells.push(`<div class="cell" data-col="${col}" data-row="${row}" style="grid-column:${col + 1};grid-row:${row + 1}">+</div>`);
      }
    }
    const widgets = (page.widgets || []).map((w) => {
      const b = this._box(w);
      const src = this._source(w);
      const srcText = typeof src === "string" ? src : src ? Object.values(src).join(", ") : "";
      return `<div class="widget ${w.id === this._selected ? "selected" : ""} ${srcText || w.type === "clock" || w.text ? "" : "nosource"}"
          data-id="${esc(w.id)}" style="grid-column:${b.col + 1} / span ${b.cs};grid-row:${b.row + 1} / span ${b.rs}">
          <div class="wtype">${esc(this._typeName(w.type))}${w.icon ? ` · ${esc(w.icon.replace(/^mdi:/, ""))}` : ""}</div>
          <div class="wlabel">${esc(w.label || w.text || "")}</div>
          <div class="wsource">${esc(srcText)}</div>
          <div class="resize" data-id="${esc(w.id)}"></div>
        </div>`;
    }).join("");
    return `
      <div class="tabs">${tabs}<button class="tab add" id="add-page">+ ${esc(this._t("add_page"))}</button></div>
      <div class="pagebar">
        <label>${esc(this._t("page_title"))} <input id="page-title" value="${esc(page.title || "")}" maxlength="39"></label>
        <label>${esc(this._t("grid"))} <select id="cols">${options(cols)}</select> × <select id="rows">${options(rows)}</select></label>
        <label><input type="checkbox" id="nav" ${page.nav === false ? "" : "checked"}> ${esc(this._t("nav"))}</label>
        <label><input type="radio" id="home" ${page.id === home ? "checked" : ""}> ${esc(this._t("home"))}</label>
        ${this._pages.length > 1 ? `<button id="delete-page" class="danger">${esc(this._t("delete_page"))}</button>` : ""}
      </div>
      <div class="main">
        <div class="canvas-wrap">
          <div class="canvas" id="canvas" style="grid-template-columns:repeat(${cols},1fr);grid-template-rows:repeat(${rows},1fr);aspect-ratio:${ratio}">
            ${cells.join("")}${widgets}
          </div>
          <p class="hint">${esc(this._t("add_hint"))}</p>
        </div>
        <div class="props">${this._renderProps()}</div>
      </div>
      ${this._datalist()}`;
  }

  _datalist() {
    const states = this._hass?.states || {};
    const ids = Object.keys(states).sort();
    return `<datalist id="entities">${ids.map((id) =>
      `<option value="${esc(id)}">${esc(states[id].attributes?.friendly_name || "")}</option>`).join("")}</datalist>`;
  }

  _renderProps() {
    const w = this._widget(this._selected);
    if (!w) return `<p class="hint">${esc(this._t("none_selected"))}</p>`;
    const types = Object.keys(this._catalog || {});
    // min, max, step and modes come with the target and mode entities, not from entities of their own
    const fields = (this._catalog?.[w.type]?.fields || []).filter((f) => !META_FIELDS.includes(f));
    const controls = this._catalog?.[w.type]?.controls || [];
    const src = this._source(w);
    const perField = (src && typeof src === "object") || this._fieldMode.has(w.id);
    const actions = ["", ...(this._actions || ["toggle", "press", "page"])];
    const actionNames = { "": this._t("no_action"), toggle: this._t("toggle"), press: this._t("press"), page: this._t("page") };
    const others = Object.entries(w.source || {}).filter(([k]) => k !== SOURCE);
    const b = this._box(w);
    let sourceHtml = "";
    if (fields.length) {
      const domains = TYPE_DOMAINS[w.type];
      sourceHtml = `<fieldset><legend>${esc(this._t("source"))}</legend>
        ${fields.length > 1 ? `<label><input type="radio" name="mode" value="one" ${perField ? "" : "checked"}> ${esc(this._t("one_entity"))}</label>
          <label><input type="radio" name="mode" value="fields" ${perField ? "checked" : ""}> ${esc(this._t("per_field"))}</label>` : ""}
        ${perField
          ? fields.map((f) => `<label class="field">${esc(this._fieldName(f))}
              <input list="entities" data-field="${esc(f)}" value="${esc(src?.[f] || "")}" placeholder="sensor.…"></label>`).join("")
          : `<label class="field">${esc(this._t("entity"))}
              <input list="entities" id="entity" value="${esc(typeof src === "string" ? src : "")}"
                placeholder="${esc(domains ? domains[0] + ".…" : "sensor.…")}"></label>`}
        ${others.length ? `<p class="others">${esc(this._t("other_sources"))}: ${others.map(([k, v]) =>
          `${esc(k)}: ${esc(typeof v === "string" ? v : Object.values(v).join(", "))}`).join("; ")}</p>` : ""}
      </fieldset>`;
    } else if (w.type === "button") {
      sourceHtml = `<fieldset><legend>${esc(this._t("source"))}</legend>
        <label class="field">${esc(this._t("entity"))}<input list="entities" id="entity" value="${esc(typeof src === "string" ? src : "")}" placeholder="scene.…"></label></fieldset>`;
    }
    return `
      <div class="pid">${esc(w.id)}</div>
      <label class="field">${esc(this._t("type"))}
        <select id="type">${types.map((t) => `<option value="${t}" ${t === w.type ? "selected" : ""}>${esc(this._typeName(t))}</option>`).join("")}</select></label>
      <label class="field">${esc(this._t("label"))}<input id="label" value="${esc(w.label || "")}" maxlength="39"></label>
      ${w.type !== "clock" ? `<label class="field">${esc(this._t("icon"))}<input id="icon" value="${esc(w.icon || "")}" placeholder="${esc(this._t("icon_hint"))}" maxlength="31"></label>` : ""}
      ${w.type === "text" ? `<label class="field">${esc(this._t("text"))}<input id="text" value="${esc(w.text || "")}" placeholder="${esc(this._t("text_hint"))}" maxlength="63"></label>` : ""}
      ${controls.length
        ? `<p class="others">${esc(this._t("controls"))}: ${esc(controls.map((c) => CONTROL_NAMES[this._lang()][c] || c).join(", "))}</p>`
        : w.type !== "clock" ? `<label class="field">${esc(this._t("action"))}
            <select id="action">${actions.map((a) => `<option value="${a}" ${(w.action || "") === a ? "selected" : ""}>${esc(actionNames[a] || a)}</option>`).join("")}</select></label>
          ${w.action === "page" ? `<label class="field">${esc(this._t("target_page"))}
            <select id="target">${this._pages.map((p) => `<option value="${esc(p.id)}" ${w.target_page === p.id ? "selected" : ""}>${esc(p.title || p.id)}</option>`).join("")}</select></label>` : ""}`
        : ""}
      ${sourceHtml}
      <p class="others">${esc(this._t("position"))}: ${b.col + 1}/${b.row + 1} · ${esc(this._t("size"))}: ${b.cs}×${b.rs}</p>
      <div class="row"><button id="duplicate">${esc(this._t("duplicate"))}</button>
        <button id="delete" class="danger">${esc(this._t("delete"))}</button></div>`;
  }

  _bind() {
    const root = this.shadowRoot;
    const $ = (id) => root.getElementById(id);
    root.querySelectorAll(".tab[data-page]").forEach((b) => (b.onclick = () => {
      this._page = Number(b.dataset.page);
      this._selected = null;
      this._render();
    }));
    $("add-page").onclick = () => this._addPage();
    const page = this._current;
    $("page-title").onchange = (e) => { page.title = clipBytes(e.target.value, TITLE_BYTES); this._changed(); };
    const regrid = () => {
      const cols = Number($("cols").value), rows = Number($("rows").value);
      const outside = (page.widgets || []).some((w) => { const b = this._box(w); return b.col + b.cs > cols || b.row + b.rs > rows; });
      if (outside) {
        this._error = this._t("outside");
        this._render();
        return;
      }
      page.grid = { cols, rows };
      this._error = "";
      this._changed();
    };
    $("cols").onchange = regrid;
    $("rows").onchange = regrid;
    $("nav").onchange = (e) => { if (e.target.checked) delete page.nav; else page.nav = false; this._changed(); };
    $("home").onchange = () => { this._layout.home = page.id; this._changed(); };
    if ($("delete-page")) $("delete-page").onclick = () => this._deletePage();

    root.querySelectorAll(".cell").forEach((c) => (c.onclick = () => this._addWidget(Number(c.dataset.col), Number(c.dataset.row))));
    root.querySelectorAll(".widget").forEach((el) => {
      el.onpointerdown = (e) => this._startDrag(e, el.dataset.id, e.target.classList.contains("resize") ? "resize" : "move");
    });
    this._bindProps();
  }

  _bindProps() {
    const root = this.shadowRoot;
    const $ = (id) => root.getElementById(id);
    const w = this._widget(this._selected);
    if (!w) return;
    $("type").onchange = (e) => {
      w.type = e.target.value;
      if (this._new.has(w.id)) { // not on the device yet: the id follows the type
        this._new.delete(w.id);
        const others = this._allWidgets().filter((o) => o !== w).map((o) => o.id);
        if (this._fieldMode.delete(w.id)) this._fieldMode.add(this._uniqueId(w.type, others));
        w.id = this._uniqueId(w.type, others);
        this._new.add(w.id);
        this._selected = w.id;
      }
      if (this._hasControls(w.type) || w.type === "clock") {
        delete w.action;
        delete w.target_page;
      }
      if (w.type !== "text") delete w.text;
      const src = this._source(w);
      const fields = this._catalog?.[w.type]?.fields || [];
      if (src && typeof src === "object") { // keep the fields the new type has
        this._setSource(w, Object.fromEntries(Object.entries(src).filter(([f]) => fields.includes(f))));
      }
      if (!w.label && typeof src !== "string") w.label = this._typeName(w.type);
      this._changed();
    };
    $("label").onchange = (e) => { w.label = clipBytes(e.target.value, TITLE_BYTES); if (!w.label) delete w.label; this._changed(); };
    if ($("icon")) $("icon").onchange = (e) => {
      let icon = e.target.value.trim();
      if (icon && !icon.startsWith("mdi:")) icon = "mdi:" + icon;
      if (icon) w.icon = icon; else delete w.icon;
      this._changed();
    };
    if ($("text")) $("text").onchange = (e) => { if (e.target.value) w.text = clipBytes(e.target.value, TEXT_BYTES); else delete w.text; this._changed(); };
    if ($("action")) $("action").onchange = (e) => {
      if (e.target.value) w.action = e.target.value; else delete w.action;
      if (w.action === "page") w.target_page = w.target_page || this._pages[0].id; else delete w.target_page;
      this._changed();
    };
    if ($("target")) $("target").onchange = (e) => { w.target_page = e.target.value; this._changed(); };
    if ($("entity")) $("entity").onchange = (e) => {
      const entity = e.target.value.trim();
      this._setSource(w, entity);
      if (entity && !w.label) w.label = clipBytes(this._hass?.states?.[entity]?.attributes?.friendly_name || "", TITLE_BYTES);
      this._changed();
    };
    root.querySelectorAll("input[data-field]").forEach((input) => (input.onchange = () => {
      const src = { ...(typeof this._source(w) === "object" ? this._source(w) : {}) };
      const value = input.value.trim();
      if (value) src[input.dataset.field] = value; else delete src[input.dataset.field];
      this._setSource(w, src);
      this._changed();
    }));
    root.querySelectorAll("input[name=mode]").forEach((r) => (r.onchange = () => {
      const src = this._source(w);
      const first = (this._catalog?.[w.type]?.fields || [])[0];
      if (r.value === "fields") {
        this._fieldMode.add(w.id);
        this._setSource(w, typeof src === "string" && first ? { [first]: src } : src);
      } else {
        this._fieldMode.delete(w.id);
        this._setSource(w, typeof src === "object" ? Object.values(src)[0] || "" : src);
      }
      this._changed();
    }));
    $("delete").onclick = () => this._deleteWidget();
    $("duplicate").onclick = () => this._duplicate();
  }

  // ---- Dragging -----------------------------------------------------------------------------------
  _startDrag(e, id, mode) {
    const w = this._widget(id);
    const canvas = this.shadowRoot.getElementById("canvas");
    if (!w || !canvas) return;
    e.preventDefault();
    const el = e.currentTarget;
    try {
      el.setPointerCapture(e.pointerId); // keep the moves while the pointer leaves the widget
    } catch (_err) {
      // synthetic pointers (tests) cannot be captured
    }
    const rect = canvas.getBoundingClientRect();
    const { cols, rows } = this._grid(this._current);
    const drag = { id, mode, x: e.clientX, y: e.clientY, cw: rect.width / cols, ch: rect.height / rows, start: this._box(w), box: this._box(w), moved: false, el };
    this._drag = drag;
    el.onpointermove = (ev) => {
      const dc = Math.round((ev.clientX - drag.x) / drag.cw);
      const dr = Math.round((ev.clientY - drag.y) / drag.ch);
      if (Math.abs(ev.clientX - drag.x) > 4 || Math.abs(ev.clientY - drag.y) > 4) drag.moved = true;
      const s = drag.start;
      const box = mode === "move"
        ? { ...s, col: Math.min(Math.max(0, s.col + dc), cols - s.cs), row: Math.min(Math.max(0, s.row + dr), rows - s.rs) }
        : { ...s, cs: Math.min(Math.max(1, s.cs + dc), cols - s.col), rs: Math.min(Math.max(1, s.rs + dr), rows - s.row) };
      drag.box = box;
      const ok = this._free(box, id);
      el.style.gridColumn = `${box.col + 1} / span ${box.cs}`;
      el.style.gridRow = `${box.row + 1} / span ${box.rs}`;
      el.classList.toggle("blocked", !ok);
    };
    el.onpointerup = el.onpointercancel = () => {
      el.onpointermove = el.onpointerup = el.onpointercancel = null;
      this._drag = null;
      const b = drag.box, s = drag.start;
      const changed = b.col !== s.col || b.row !== s.row || b.cs !== s.cs || b.rs !== s.rs;
      if (!drag.moved || !changed) { // a click: select
        this._selected = id;
        this._error = "";
        this._render();
        return;
      }
      if (!this._free(b, id)) {
        this._error = this._t("overlap");
        this._render();
        return;
      }
      Object.assign(w, { col: b.col, row: b.row, col_span: b.cs, row_span: b.rs });
      if (w.col_span === 1) delete w.col_span;
      if (w.row_span === 1) delete w.row_span;
      this._selected = id;
      this._error = "";
      this._changed();
    };
  }
}

const STYLE = `
  :host { display: block; font-family: var(--paper-font-body1_-_font-family, Roboto, system-ui, sans-serif); background: var(--primary-background-color, #fafafa); min-height: 100vh; color: var(--primary-text-color, #212121); }
  .toolbar { display: flex; align-items: center; height: var(--header-height, 56px); padding: 0 12px; gap: 8px;
    background: var(--app-header-background-color, var(--primary-color, #03a9f4)); color: var(--app-header-text-color, #fff); }
  .toolbar .title { font-size: 20px; } .toolbar .spacer { flex: 1; }
  .toolbar button { color: inherit; border-color: rgba(255,255,255,.5); }
  .toolbar button.primary { background: var(--app-header-text-color, #fff); color: var(--primary-color, #03a9f4); border: none; }
  .toolbar button.icon { font-size: 20px; border: none; padding: 4px 10px; }
  .dirty { font-size: 13px; opacity: .85; }
  .content { padding: 16px; max-width: 1400px; margin: 0 auto; }
  button { font: inherit; font-size: 14px; border: 1px solid var(--divider-color, rgba(0,0,0,.12)); border-radius: 18px; background: none;
    color: var(--primary-color, #03a9f4); padding: 6px 14px; cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  button.danger { color: var(--error-color, #db4437); }
  .error { color: var(--error-color, #db4437); margin-bottom: 12px; }
  .message { color: var(--success-color, #43a047); margin-bottom: 12px; }
  .hint, .others { color: var(--secondary-text-color, #727272); font-size: 13px; }
  .tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
  .tab.active { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); border-color: var(--primary-color, #03a9f4); }
  .pagebar { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; margin-bottom: 12px; font-size: 14px; }
  input, select { font: inherit; font-size: 14px; padding: 5px 8px; border: 1px solid var(--divider-color, rgba(0,0,0,.12)); border-radius: 6px;
    background: var(--card-background-color, #fff); color: var(--primary-text-color, #212121); }
  input[type=checkbox], input[type=radio] { padding: 0; }
  .main { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 16px; align-items: start; }
  @media (max-width: 900px) { .main { grid-template-columns: 1fr; } }
  .canvas { display: grid; gap: 8px; padding: 8px; border-radius: 14px; background: var(--secondary-background-color, #e5e5e5);
    position: relative; user-select: none; touch-action: none; }
  .cell { border: 1px dashed var(--divider-color, rgba(0,0,0,.12)); border-radius: 10px; display: flex; align-items: center; justify-content: center;
    color: var(--secondary-text-color, #727272); cursor: pointer; font-size: 20px; opacity: .6; min-height: 40px; }
  .cell:hover { opacity: 1; border-color: var(--primary-color, #03a9f4); color: var(--primary-color, #03a9f4); }
  .widget { background: var(--card-background-color, #fff); border: 2px solid transparent; border-radius: 10px; padding: 8px 10px;
    cursor: grab; position: relative; overflow: hidden; z-index: 1; box-shadow: 0 1px 3px rgba(0,0,0,.15); }
  .widget.selected { border-color: var(--primary-color, #03a9f4); }
  .widget.nosource { border-style: dashed; border-color: var(--warning-color, #ffa600); }
  .widget.blocked { border-color: var(--error-color, #db4437); opacity: .7; }
  .wtype { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: var(--secondary-text-color, #727272); }
  .wlabel { font-size: 15px; font-weight: 500; margin-top: 2px; }
  .wsource { font-size: 12px; color: var(--secondary-text-color, #727272); word-break: break-all; margin-top: 2px; }
  .resize { position: absolute; right: 0; bottom: 0; width: 18px; height: 18px; cursor: nwse-resize;
    background: linear-gradient(135deg, transparent 50%, var(--primary-color, #03a9f4) 50%); border-bottom-right-radius: 8px; }
  .props { background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, rgba(0,0,0,.12)); border-radius: 12px; padding: 14px; }
  .pid { font-family: monospace; font-size: 12px; color: var(--secondary-text-color, #727272); margin-bottom: 8px; }
  label.field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--secondary-text-color, #727272); margin-bottom: 10px; }
  label.field input, label.field select { color: var(--primary-text-color, #212121); }
  fieldset { border: 1px solid var(--divider-color, rgba(0,0,0,.12)); border-radius: 8px; margin: 6px 0 10px; padding: 8px 10px; }
  legend { font-size: 13px; color: var(--secondary-text-color, #727272); padding: 0 4px; }
  fieldset > label:not(.field) { display: inline-flex; gap: 4px; margin: 0 12px 8px 0; font-size: 13px; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
`;

customElements.define("wb-display-editor", WbDisplayEditor);
