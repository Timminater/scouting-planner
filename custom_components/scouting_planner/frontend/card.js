// Lovelace resource. Calendar dates are interpreted in the installation's time zone.
const encode = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const addDays = (day, n) => {
  const value = new Date(day + "T12:00:00Z");
  value.setUTCDate(value.getUTCDate() + n);
  return value.toISOString().slice(0, 10);
};
const monday = (day) =>
  addDays(day, -((new Date(day + "T12:00Z").getUTCDay() + 6) % 7));
const btn = (label, action, attrs = "") =>
  '<button type="button" data-action="' +
  action +
  '" ' +
  attrs +
  ">" +
  encode(label) +
  "</button>";
const opt = (v, label, selected) =>
  '<option value="' +
  encode(v) +
  '" ' +
  (v === selected ? "selected" : "") +
  ">" +
  encode(label) +
  "</option>";
const field = (label, input) => "<label>" + encode(label) + input + "</label>";
const input = (name, value, type = "text", attrs = "") =>
  '<input name="' +
  name +
  '" type="' +
  type +
  '" value="' +
  encode(value) +
  '" ' +
  attrs +
  ">";
const timeAt = (seconds, zone) => {
  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(seconds * 1000));
  return parts.replace(" ", "T");
};
const dateLabel = (d) =>
  new Intl.DateTimeFormat("nl-NL", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(d + "T12:00Z"));
const style = `
:host{display:block;font-family:var(--ha-font-family-body,system-ui,sans-serif);color:var(--primary-text-color,#243635)}
ha-card{display:block;padding:clamp(12px,2vw,26px);background:var(--card-background-color,white);border-radius:16px}
h2,h3{margin:.2em 0 .6em} nav,.actions,.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}nav{margin-bottom:14px}
button,input,select{font:inherit;color:inherit}button{cursor:pointer;border:1px solid var(--divider-color,#b7ccca);background:var(--card-background-color,white);padding:.45em .72em;border-radius:7px}
button[aria-pressed=true],button.primary{background:#176054;color:white}button:disabled{opacity:.5;cursor:default}
.wrap{overflow:auto;margin:12px 0}table{border-collapse:collapse;width:100%;min-width:650px}th,td{padding:6px;text-align:left;vertical-align:top;border-bottom:1px solid var(--divider-color,#cad7d5)}
th:first-child{position:sticky;left:0;background:var(--card-background-color,white);z-index:1;width:8em}
td{min-width:75px}.event{font-size:.85em;background:#d7efe7;color:#143e32;display:block;text-align:left;width:100%;margin:2px 0;border-left:4px solid #297d5b}.verhuur{background:#fff0d8;color:#503b17;border-color:#ad7827}
.timeline{position:relative;min-width:600px;background:repeating-linear-gradient(to right,transparent 0 calc(4.1667% - 1px),var(--divider-color,#dae5e1) calc(4.1667% - 1px) 4.1667%)}.timeline .event{position:absolute;height:30px;white-space:nowrap;overflow:hidden;padding:3px}
.panel{margin-top:14px;border-top:1px solid var(--divider-color,#b7ccca);padding-top:15px}form{display:grid;gap:10px;max-width:740px}label{display:grid;gap:4px}input,select{background:var(--card-background-color,white);border:1px solid var(--divider-color,#a5b8b5);padding:6px;border-radius:5px}fieldset{border:1px solid var(--divider-color,#b7ccca);border-radius:7px}fieldset label{display:flex;align-items:center;gap:6px}fieldset input[type=number]{width:4em}.notice{font-weight:600}.muted{color:var(--secondary-text-color,#53635e)}[hidden]{display:none!important}
`;

class ScoutingPlanner extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.days = 7;
    this.panel = "";
    this.seq = 0;
    this.shadowRoot.addEventListener("click", (e) =>
      this.click(e).catch((err) => this.note(err.message || String(err))),
    );
    this.shadowRoot.addEventListener("submit", (e) => {
      e.preventDefault();
      this.submit(e.target).catch((err) =>
        this.note(err.message || String(err)),
      );
    });
    this.shadowRoot.addEventListener("change", (e) => {
      const f = e.target.form;
      if (e.target.name === "weekly")
        f.elements.until.disabled = !e.target.checked;
      if (e.target.name === "kind" && !this.selected && f.elements.weekly) {
        f.elements.weekly.checked = e.target.value === "opkomst";
        f.elements.until.disabled = !f.elements.weekly.checked;
      }
      if (e.target.name === "jump") {
        this.focusDay = e.target.value;
        this.panel = "";
        this.refresh();
      }
    });
  }
  setConfig(config) {
    this.config = config;
  }
  set hass(value) {
    this._hass = value;
    if (!this.focusDay)
      this.focusDay = timeAt(Date.now() / 1000, value.config.time_zone).slice(
        0,
        10,
      );
    if (this.isConnected && !this.started) this.start();
  }
  connectedCallback() {
    if (this._hass) this.start();
  }
  disconnectedCallback() {
    clearInterval(this.timer);
    this.started = false;
    this.seq++;
  }
  start() {
    if (this.started) return;
    this.started = true;
    this.refresh();
    this.timer = setInterval(() => {
      if (!this.panel) this.refresh();
    }, 30000);
  }
  getCardSize() {
    return 7;
  }
  async refresh() {
    const seq = ++this.seq;
    this.first = this.days === 7 ? monday(this.focusDay) : this.focusDay;
    try {
      const data = await this._hass.callWS({
        type: "scouting_planner/view",
        start: this.first,
        days: this.days,
      });
      if (seq !== this.seq) return;
      this.data = data;
      this.render();
    } catch (err) {
      if (seq !== this.seq) return;
      if (!this.data)
        this.shadowRoot.innerHTML =
          "<ha-card>Ruimteplanner laden mislukt. " +
          btn("Opnieuw laden", "reload") +
          '<p role="status"></p></ha-card>';
      this.note(err.message || String(err));
    }
  }
  note(text) {
    const n = this.shadowRoot.querySelector("[role=status]");
    if (n) n.textContent = text;
  }
  get rooms() {
    return Object.entries(this.data.rooms);
  }
  get admin() {
    return this.data.role === "coord";
  }
  local(t) {
    return timeAt(t, this.data.timezone);
  }
  bookButton(e, r, attrs = "") {
    const title =
      this.local(e.start).slice(-5) +
      "–" +
      this.local(e.ends[r]).slice(-5) +
      " " +
      e.title +
      (e.weekly ? " ↻" : "");
    return btn(
      title,
      "detail",
      'class="event ' +
        e.kind +
        '" data-i="' +
        this.data.events.indexOf(e) +
        '" data-room="' +
        r +
        '" title="' +
        encode(title) +
        '" ' +
        attrs,
    );
  }
  grid() {
    const dates = Array.from({ length: this.days }, (_, i) =>
      addDays(this.first, i),
    );
    const visible = this.rooms.filter(
      ([r, room]) =>
        !room.archived || this.data.events.some((e) => r in e.rooms),
    );
    const headings =
      this.days === 7
        ? dates
            .map(
              (d) =>
                "<th>" +
                btn(dateLabel(d), "onDay", 'data-date="' + d + '"') +
                "</th>",
            )
            .join("")
        : '<th><div class="row" style="justify-content:space-between;min-width:600px">' +
          ["00", "04", "08", "12", "16", "20", "24"]
            .map((h) => "<span>" + h + "</span>")
            .join("") +
          "</div></th>";
    const rows = visible.map(([r, room]) => {
      const cells = dates.map((d) => {
        const list = this.data.events.filter(
          (e) =>
            r in e.rooms &&
            this.local(e.start).slice(0, 10) <= d &&
            this.local(e.ends[r] - 1).slice(0, 10) >= d,
        );
        if (this.days === 7)
          return (
            "<td>" + list.map((e) => this.bookButton(e, r)).join("") + "</td>"
          );
        const laneEnds = [];
        const minutes = (t) => {
          const s = this.local(t);
          return s.slice(0, 10) < d
            ? 0
            : s.slice(0, 10) > d
              ? 1440
              : Number(s.slice(11, 13)) * 60 + Number(s.slice(14));
        };
        const blocks = list.map((e) => {
          let lane = laneEnds.findIndex((end) => end <= e.start);
          if (lane === -1) lane = laneEnds.length;
          laneEnds[lane] = e.ends[r];
          const x = minutes(e.start),
            width = Math.max(1, minutes(e.ends[r]) - x);
          return this.bookButton(
            e,
            r,
            'style="left:' +
              x / 14.4 +
              "%;width:" +
              width / 14.4 +
              "%;top:" +
              lane * 33 +
              'px"',
          );
        });
        return (
          '<td><div class="timeline" style="height:' +
          Math.max(1, laneEnds.length) * 33 +
          'px">' +
          blocks.join("") +
          "</div></td>"
        );
      });
      return (
        '<tr><th scope="row">' +
        encode(room.name) +
        (room.archived ? " (archief)" : "") +
        "</th>" +
        cells.join("") +
        "</tr>"
      );
    });
    return (
      '<div class="wrap"><table><thead><tr><th>Ruimte</th>' +
      headings +
      "</tr></thead><tbody>" +
      rows.join("") +
      "</tbody></table></div>"
    );
  }
  render() {
    const role = this.data.role;
    this.shadowRoot.innerHTML =
      "<style>" +
      style +
      "</style><ha-card><h2>Ruimteplanner</h2><nav>" +
      btn("Vorige", "prev") +
      btn("Vandaag", "today") +
      btn("Volgende", "next") +
      input("jump", this.focusDay, "date", 'aria-label="Ga naar datum"') +
      btn("Dag", "day", 'aria-pressed="' + (this.days === 1) + '"') +
      btn("Week", "week", 'aria-pressed="' + (this.days === 7) + '"') +
      (role !== "viewer"
        ? btn("Nieuwe boeking", "new", 'class="primary"')
        : "") +
      (this.admin ? btn("Ruimtes en toegang", "manage") : "") +
      "</nav><strong>" +
      dateLabel(this.first) +
      (this.days === 7 ? " – " + dateLabel(addDays(this.first, 6)) : "") +
      "</strong>" +
      this.grid() +
      '<div class="panel" ' +
      (!this.panel ? "hidden" : "") +
      '></div><p class="notice" role="status" aria-live="polite"></p></ha-card>';
    if (this.panel) this.showPanel();
  }
  showPanel() {
    const el = this.shadowRoot.querySelector(".panel");
    el.hidden = false;
    const close = btn("Sluiten", "close");
    if (this.panel === "manage") {
      const list = this.rooms
        .map(
          ([id, r]) =>
            "<p>" +
            encode(r.name) +
            " · " +
            r.idle +
            " °C" +
            (r.archived ? " · buiten gebruik" : "") +
            " " +
            btn(
              r.archived ? "Herstellen" : "Wijzigen",
              "room",
              'data-room="' + id + '"',
            ) +
            (!r.archived
              ? btn(
                  "Buiten gebruik stellen",
                  "archive",
                  'data-room="' + id + '"',
                )
              : "") +
            "</p>",
        )
        .join("");
      el.innerHTML =
        "<h3>Ruimtebeheer</h3>" +
        list +
        btn("Ruimte toevoegen", "room") +
        '<h3>Toegang</h3><form data-form="role">' +
        field(
          "Home Assistant-gebruikers-ID",
          input("user", "", "text", "required"),
        ) +
        field(
          "Rol",
          '<select name="role">' +
            opt("lead", "Leiding") +
            opt("tenant", "Verhuur") +
            opt("viewer", "Alleen kijken") +
            "</select>",
        ) +
        "<button>Rol opslaan</button></form>" +
        Object.entries(this.data.roles)
          .map(
            ([id, r]) =>
              "<small>" + encode(id) + " · " + encode(r) + "</small><br>",
          )
          .join("") +
        close;
    } else if (this.panel === "room") {
      const r = this.data.rooms[this.room] || {
        name: "",
        idle: 14,
        preheat: 0,
        climate: "",
      };
      const climates = Object.keys(this._hass.states || {}).filter((k) =>
        k.startsWith("climate."),
      );
      el.innerHTML =
        "<h3>" +
        (!this.room
          ? "Ruimte toevoegen"
          : r.archived
            ? "Ruimte herstellen"
            : "Ruimte wijzigen") +
        '</h3><form data-form="room">' +
        field("Naam", input("name", r.name, "text", "required maxlength=100")) +
        field(
          "Basistemperatuur (°C)",
          input("idle", r.idle, "number", "min=5 max=30 step=0.1 required"),
        ) +
        field(
          "Voorverwarmen (minuten)",
          input("preheat", r.preheat, "number", "min=0 max=360 required"),
        ) +
        field(
          "Thermostaat",
          '<select name="climate">' +
            opt("", "Geen thermostaat", r.climate) +
            [...new Set([...climates, ...(r.climate ? [r.climate] : [])])]
              .map((c) => opt(c, c, r.climate))
              .join("") +
            "</select>",
        ) +
        "<small>" +
        (this.data.control
          ? "Aansturing staat aan."
          : "Simulatie. De planner berekent de doeltemperatuur.") +
        '</small><div><button class="primary">Ruimte opslaan</button> ' +
        close +
        "</div></form>";
    } else if (this.panel === "detail") {
      const e = this.selected,
        r = this.room,
        mine = this.admin || e.mine,
        now = Date.now() / 1000;
      const edit = mine && (this.admin || this.data.role === "lead");
      const active = e.start <= now && now < e.ends[r];
      let actions = "";
      if (edit && e.start >= now)
        actions +=
          btn("Alleen deze datum wijzigen", "edit") +
          (e.weekly ? btn("Deze en volgende wijzigen", "future") : "") +
          btn("Deze datum afzeggen", "cancel") +
          (e.weekly ? btn("Reeks vanaf hier stoppen", "stop") : "");
      if (active && edit)
        actions +=
          btn("Verleng met 30 min", "extend") +
          btn("Geef ruimte vrij", "release");
      if (
        active &&
        e.mine &&
        this.data.role === "tenant" &&
        !e.requests.includes(r)
      )
        actions += btn("Vraag 30 min extra aan", "request");
      if (e.requests.includes(r))
        actions +=
          " <strong>Verlenging aangevraagd</strong> " +
          (this.admin ? btn("Afwijzen", "deny") : "");
      el.innerHTML =
        "<h3>" +
        encode(e.title) +
        "</h3><p>" +
        encode(this.local(e.start).replace("T", " ")) +
        " · " +
        (e.shared ? "Delen toegestaan" : "Exclusief") +
        "</p>" +
        Object.entries(e.rooms)
          .map(
            ([k, t]) =>
              "<p>" +
              encode(this.data.rooms[k].name) +
              " · " +
              t +
              " °C · tot " +
              encode(this.local(e.ends[k]).replace("T", " ")) +
              "</p>",
          )
          .join("") +
        "<p>Geselecteerde ruimte: " +
        encode(this.data.rooms[r].name) +
        '</p><div class="actions">' +
        actions +
        close +
        "</div>";
    } else {
      const e = this.selected;
      const start = e ? this.local(e.start) : this.focusDay + "T19:00";
      const end = e ? this.local(e.end) : this.focusDay + "T21:00";
      const kind =
        e?.kind || (this.data.role === "tenant" ? "verhuur" : "opkomst");
      const weekly = e?.weekly ?? kind === "opkomst";
      el.innerHTML =
        "<h3>" +
        (!e
          ? "Nieuwe boeking"
          : this.scope === "future"
            ? "Deze en volgende opkomsten"
            : "Alleen deze datum") +
        '</h3><form data-form="booking">' +
        field(
          "Naam van de activiteit",
          input("title", e?.title || "", "text", "required maxlength=100"),
        ) +
        field(
          "Soort",
          '<select name="kind">' +
            (this.data.role !== "tenant"
              ? opt("opkomst", "Opkomst", kind)
              : "") +
            (this.data.role !== "lead" ? opt("verhuur", "Verhuur", kind) : "") +
            "</select>",
        ) +
        '<div class="row">' +
        field("Begin", input("start", start, "datetime-local", "required")) +
        field("Einde", input("end", end, "datetime-local", "required")) +
        "</div>" +
        (!e
          ? '<div class="row">' +
            field(
              "Wekelijks",
              input("weekly", "1", "checkbox", weekly ? "checked" : ""),
            ) +
            field(
              "Laatste datum (optioneel)",
              input("until", "", "date", weekly ? "" : "disabled"),
            ) +
            "</div>"
          : "") +
        "<fieldset><legend>Ruimtes en gewenste temperatuur</legend>" +
        this.rooms
          .filter(([, v]) => !v.archived)
          .map(
            ([id, r]) =>
              "<label>" +
              input(
                "room",
                id,
                "checkbox",
                e && id in e.rooms ? "checked" : "",
              ) +
              encode(r.name) +
              input(
                "goal_" + id,
                e?.rooms[id] ?? 18,
                "number",
                'min=5 max=30 step=0.1 aria-label="Temperatuur ' +
                  encode(r.name) +
                  '"',
              ) +
              " °C</label>",
          )
          .join("") +
        "</fieldset>" +
        field(
          "Gebruik",
          '<select name="shared">' +
            opt("no", "Exclusief", e?.shared ? "yes" : "no") +
            opt(
              "yes",
              "Delen bij gelijke temperatuur",
              e?.shared ? "yes" : "no",
            ) +
            "</select>",
        ) +
        '<div class="actions">' +
        btn("Controleer overlap", "preview") +
        '<button class="primary">Boeking opslaan</button>' +
        close +
        "</div></form>";
    }
  }
  async mutate(action, payload, preview = false) {
    if (this.busy) return;
    this.busy = true;
    try {
      const result = await this._hass.callWS({
        type: "scouting_planner/change",
        action,
        payload,
        version: this.data.version,
        preview,
      });
      if (preview) {
        const shared = result.shared_rooms.length
          ? " Gedeeld met een andere boeking in " +
            result.shared_rooms.join(", ") +
            "."
          : "";
        this.note(
          "De gekozen ruimtes en tijden passen in de planning." + shared,
        );
        return;
      }
      this.panel = ["room", "archive", "role"].includes(action) ? "manage" : "";
      this.selected = null;
      await this.refresh();
      this.note("Opgeslagen.");
    } finally {
      this.busy = false;
    }
  }
  submit(form, preview = false) {
    const f = new FormData(form),
      p = Object.fromEntries(f);
    if (form.dataset.form === "room")
      return this.mutate("room", {
        ...p,
        id: this.room || null,
        idle: Number(p.idle),
        preheat: Number(p.preheat),
      });
    if (form.dataset.form === "role") return this.mutate("role", p);
    const e = this.selected;
    const rooms = Object.fromEntries(
      f.getAll("room").map((id) => [id, Number(f.get("goal_" + id))]),
    );
    return this.mutate(
      e ? "edit" : "create",
      {
        title: p.title,
        kind: p.kind,
        start: p.start,
        end: p.end,
        rooms,
        shared: p.shared === "yes",
        weekly: !!p.weekly,
        until: p.until || null,
        ...(e ? { id: e.id, key: e.key, scope: this.scope } : {}),
      },
      preview,
    );
  }
  async click(ev) {
    const b = ev.target.closest("[data-action]");
    if (!b) return;
    const a = b.dataset.action,
      e = this.selected;
    if (
      ["prev", "today", "next", "onDay", "week", "day", "reload"].includes(a)
    ) {
      if (a === "prev" || a === "next")
        this.focusDay = addDays(
          this.focusDay,
          (a === "prev" ? -1 : 1) * this.days,
        );
      if (a === "today")
        this.focusDay = timeAt(
          Date.now() / 1000,
          this._hass.config.time_zone,
        ).slice(0, 10);
      if (a === "onDay") this.focusDay = b.dataset.date;
      if (a === "week") this.days = 7;
      if (a === "day" || a === "onDay") this.days = 1;
      this.panel = "";
      await this.refresh();
      return;
    }
    if (a === "preview") {
      const form = b.closest("form");
      if (form.reportValidity()) await this.submit(form, true);
      return;
    }
    if (a === "archive") {
      if (
        confirm(
          "Deze ruimte buiten gebruik stellen? Eerdere boekingen blijven zichtbaar.",
        )
      )
        await this.mutate(a, { id: b.dataset.room });
      return;
    }
    if (
      ["extend", "deny", "request", "release", "cancel", "stop"].includes(a)
    ) {
      if (
        ["cancel", "stop", "release"].includes(a) &&
        !confirm(b.textContent + "?")
      )
        return;
      await this.mutate(a === "stop" ? "cancel" : a, {
        id: e.id,
        key: e.key,
        scope: a === "stop" ? "future" : "one",
        room: this.room,
        expected_end: e.ends[this.room],
      });
      return;
    }
    this.seq++;
    if (a === "close") {
      this.panel = "";
      await this.refresh();
      return;
    }
    if (a === "detail") {
      this.selected = this.data.events[Number(b.dataset.i)];
      this.room = b.dataset.room;
    }
    if (a === "room") this.room = b.dataset.room || "";
    if (a === "new") this.selected = null;
    this.scope = a === "future" ? "future" : "one";
    this.panel = ["edit", "future", "new"].includes(a) ? "booking" : a;
    this.note("");
    this.showPanel();
  }
}
if (!customElements.get("scouting-ruimteplanner"))
  customElements.define("scouting-ruimteplanner", ScoutingPlanner);
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === "scouting-ruimteplanner")) {
  window.customCards.push({
    type: "scouting-ruimteplanner",
    name: "Scouting Ruimteplanner",
    description: "Plan opkomsten en verhuur per ruimte.",
  });
}
