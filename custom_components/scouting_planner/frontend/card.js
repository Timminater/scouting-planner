// Scouting Ruimteplanner – Lovelace-kaart (vanilla JS, geen buildstap).
// Alle tijden staan in de tijdzone van de Home Assistant-installatie.

const TAG = "scouting-ruimteplanner";

// ---------- HTML met automatische escaping ----------
const RAW = Symbol("raw");
const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ENTITIES[c]);
const raw = (text) => ({ [RAW]: String(text) });
const flat = (value) =>
  value == null || value === false
    ? ""
    : Array.isArray(value)
      ? value.map(flat).join("")
      : typeof value === "object" && RAW in value
        ? value[RAW]
        : esc(value);
const html = (strings, ...values) =>
  raw(strings.reduce((out, s, i) => out + s + (i < values.length ? flat(values[i]) : ""), ""));

// ---------- datum en tijd ----------
const memo = new Map();
const cached = (key, make) => {
  if (!memo.has(key)) memo.set(key, make());
  return memo.get(key);
};
// Kalenderdagen als "jjjj-mm-dd". Rekenen op 12:00 UTC voorkomt zomertijdeffecten.
const asDate = (d) => new Date(d + "T12:00:00Z");
const addDays = (d, n) => {
  const x = asDate(d);
  x.setUTCDate(x.getUTCDate() + n);
  return x.toISOString().slice(0, 10);
};
const weekday = (d) => (asDate(d).getUTCDay() + 6) % 7; // 0 = maandag
const mondayOf = (d) => addDays(d, -weekday(d));
const monthStart = (d) => d.slice(0, 8) + "01";
const addMonths = (d, n) => {
  const x = asDate(monthStart(d));
  x.setUTCMonth(x.getUTCMonth() + n);
  return x.toISOString().slice(0, 10);
};
const daysBetween = (a, b) => Math.round((asDate(b) - asDate(a)) / 86400000);
const isoWeek = (d) => {
  const thursday = addDays(d, 3 - weekday(d));
  return Math.floor(daysBetween(thursday.slice(0, 4) + "-01-01", thursday) / 7) + 1;
};
const pad = (n) => String(n).padStart(2, "0");
// Wandklok-rekenen op "jjjj-mm-ddTuu:mm" (voor formuliervelden).
const wallAdd = (s, minutes) =>
  new Date(Date.parse(s + ":00Z") + minutes * 60000).toISOString().slice(0, 16);
const wallDiff = (a, b) => (Date.parse(b + ":00Z") - Date.parse(a + ":00Z")) / 60000;
const wallTime = (seconds, zone) =>
  cached(
    "wall|" + zone,
    () =>
      new Intl.DateTimeFormat("sv-SE", {
        timeZone: zone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      }),
  )
    .format(new Date(seconds * 1000))
    .replace(" ", "T");
const dayText = (d, options) =>
  cached(
    "day|" + JSON.stringify(options),
    () => new Intl.DateTimeFormat("nl-NL", { ...options, timeZone: "UTC" }),
  ).format(asDate(d));
const shortDay = (d) => dayText(d, { weekday: "short", day: "numeric", month: "short" });
const longDay = (d) => dayText(d, { weekday: "long", day: "numeric", month: "long" });
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const degrees = (v) => String(v).replace(".", ",") + " °C";
const message = (err) => err?.message || String(err);
const WEEKDAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"];
const WEEKDAY_NAMES = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"];
const REPEAT_LABELS = {
  once: "Eenmalig",
  weekly: "Wekelijks",
  biweekly: "Eens per 2 weken",
  monthly: "Maandelijks",
};
const repeatOf = (event) => event.repeat ?? (event.weekly ? "weekly" : "once");
const recurring = (event) => repeatOf(event) !== "once";
const monthChoices = (start) => {
  const day = Number(start.slice(8));
  const name = WEEKDAY_NAMES[weekday(start)];
  const choices = { date: `De ${day}e van de maand` };
  if (day <= 28) {
    const ordinal = ["eerste", "tweede", "derde", "vierde"][Math.floor((day - 1) / 7)];
    choices.weekday = `De ${ordinal} ${name}`;
  }
  if (addDays(start, 7) >= addMonths(start, 1)) choices.last = `De laatste ${name}`;
  return choices;
};
const repeatLabel = (event) => {
  const repeat = repeatOf(event);
  if (repeat !== "monthly" || !event.month_start) return REPEAT_LABELS[repeat];
  if (event.month_rule === "date") return `Maandelijks op de ${event.month_day}e`;
  return monthChoices(event.month_start)[event.month_rule] + " van de maand";
};
const nextMonthDate = (start, offset, rule) => {
  const first = addMonths(start, offset);
  const last = addDays(addMonths(first, 1), -1);
  if (rule === "last") return addDays(last, -((weekday(last) - weekday(start) + 7) % 7));
  const day = Number(start.slice(8));
  if (rule === "weekday") {
    const week = Math.floor((day - 1) / 7);
    return addDays(first, (weekday(start) - weekday(first) + 7) % 7 + week * 7);
  }
  return addDays(first, Math.min(day, Number(last.slice(8))) - 1);
};

// Controleer de wandklok in de HA-tijdzone, ook als de browser elders staat.
const localTimestamp = (stamp, zone) => {
  const utc = Date.parse(stamp + ":00Z") / 1000;
  // Gebruik bij de wintertijd de eerste van de twee mogelijke tijdstippen, zoals HA.
  const offset = wallDiff(wallAdd(stamp, -1440), wallTime(utc - 86400, zone));
  const candidate = utc - offset * 60;
  const local = wallTime(candidate, zone);
  if (local === stamp) return candidate;
  const adjusted = candidate - wallDiff(stamp, local) * 60;
  return wallTime(adjusted, zone) === stamp ? adjusted : null;
};
const nextDates = (start, end, repeat, rule, until, zone) => {
  const date = start.slice(0, 10);
  const duration = end ? wallDiff(start, end) : 0;
  const dates = [];
  for (let i = 1; i <= 5 && dates.length < 3; i++) {
    const next = repeat === "monthly"
      ? nextMonthDate(date, i, rule)
      : addDays(date, i * (repeat === "weekly" ? 7 : 14));
    if (until && next > until) break;
    const stamp = next + start.slice(10);
    if (localTimestamp(stamp, zone) !== null && localTimestamp(wallAdd(stamp, duration), zone) !== null)
      dates.push(next);
  }
  return dates;
};
const MAX_EXTENSION = 12 * 3600;

const STYLE = `
:host{--sp-opkomst:#2f8a5f;--sp-verhuur:#c27a12;--sp-accent:var(--primary-color,#03a9f4);--sp-on-accent:var(--text-primary-color,#fff);--sp-text:var(--primary-text-color,#1f2b2a);--sp-muted:var(--secondary-text-color,#5f6f6c);--sp-line:var(--divider-color,rgba(0,0,0,.12));--sp-bg:var(--card-background-color,var(--ha-card-background,#fff));--sp-soft:var(--secondary-background-color,rgba(127,127,127,.08));--sp-error:var(--error-color,#db4437);--sp-warn:var(--warning-color,#e8a33d);--sp-ok:var(--success-color,#43a047);display:block;color:var(--sp-text);font-family:var(--ha-font-family-body,system-ui,sans-serif)}
*{box-sizing:border-box}
ha-card{display:block;padding:16px;overflow:hidden}
button{font:inherit;color:inherit}
.head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.title{margin:0;font-size:1.35em;font-weight:600}
.head-actions,.nav,.row-actions,.dlg-foot{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;margin-bottom:12px}
.btn{cursor:pointer;border:1px solid var(--sp-line);background:transparent;padding:.42em .85em;border-radius:8px;line-height:1.3;white-space:nowrap}
.btn:hover{background:var(--sp-soft)}
.btn.primary{background:var(--sp-accent);border-color:var(--sp-accent);color:var(--sp-on-accent);font-weight:500}
.btn.primary:hover{filter:brightness(1.08)}
.btn.icon{padding:.42em .72em}
.btn.ghost{border-color:transparent}
.btn.danger{color:var(--sp-error)}
.btn.primary.danger{background:var(--sp-error);border-color:var(--sp-error);color:#fff}
.btn:disabled{opacity:.5;cursor:default}
.btn:focus-visible,.chip:focus-visible,.seg button:focus-visible,.dayhead:focus-visible,.add:focus-visible,.period:focus-visible,.mday:focus-visible{outline:2px solid var(--sp-accent);outline-offset:2px}
.period{border:0;background:transparent;font-weight:600;font-size:1.02em;padding:.32em .5em;cursor:pointer;border-radius:6px}
.period:hover{background:var(--sp-soft)}
.jump{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none;border:0;padding:0;margin:0}
.nav{position:relative}
.seg{display:inline-flex;border:1px solid var(--sp-line);border-radius:8px;overflow:hidden}
.seg button{cursor:pointer;border:0;background:transparent;padding:.42em .95em}
.seg button+button{border-left:1px solid var(--sp-line)}
.seg button[aria-pressed=true]{background:color-mix(in srgb,var(--sp-accent) 16%,transparent);color:var(--sp-accent);font-weight:600}
.toast{margin:0 0 10px;padding:8px 12px;border-radius:8px;border-left:4px solid var(--sp-ok);background:color-mix(in srgb,var(--sp-ok) 14%,var(--sp-bg))}
.toast.error{border-color:var(--sp-error);background:color-mix(in srgb,var(--sp-error) 12%,var(--sp-bg))}
.muted{color:var(--sp-muted)}
.wrap{overflow-x:auto}
.grid{width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed}
.grid.week{min-width:760px}
.grid.dayv{min-width:640px}
.grid col.rcol{width:9.5em}
.grid th,.grid td{border-bottom:1px solid var(--sp-line);vertical-align:top;text-align:left;padding:6px}
.grid thead th{font-weight:500;color:var(--sp-muted);border-bottom-width:2px;padding:4px 6px;vertical-align:bottom}
.grid tbody th{position:sticky;left:0;z-index:2;background:var(--sp-bg);font-weight:500}
.grid .corner{position:sticky;left:0;z-index:3;background:var(--sp-bg)}
.rname{display:block;font-weight:600;line-height:1.25;overflow-wrap:anywhere}
.rstat{display:flex;align-items:center;gap:5px;font-size:.78em;color:var(--sp-muted);margin-top:3px;white-space:nowrap}
.rstat .dot{width:7px;height:7px;border-radius:50%;background:var(--sp-line);flex:none}
.rstat.actief .dot{background:var(--sp-opkomst)}
.rstat.voorverwarmen .dot{background:var(--sp-warn)}
.warn{color:var(--sp-error)}
.dayhead{cursor:pointer;border:0;background:transparent;padding:3px 8px;border-radius:999px;display:inline-flex;gap:5px;align-items:baseline}
.dayhead:hover{background:var(--sp-soft)}
.dayhead .dn{font-weight:600;color:var(--sp-text)}
th.today .dayhead{background:var(--sp-accent);color:var(--sp-on-accent)}
th.today .dayhead .dn{color:inherit}
td.today{background:color-mix(in srgb,var(--sp-accent) 5%,transparent)}
.cell{position:relative;height:3.4em;cursor:pointer;padding-bottom:24px!important}
.cell:hover{background:var(--sp-soft)}
.add{position:absolute;right:4px;bottom:3px;border:0;background:transparent;color:var(--sp-muted);font-size:1.1em;line-height:1;padding:2px 7px;border-radius:6px;cursor:pointer;opacity:0}
.cell:hover .add,.add:focus-visible{opacity:1}
@media (hover:none){.add{opacity:.55}}
.chip{--k:var(--sp-opkomst);display:block;width:100%;text-align:left;cursor:pointer;border:0;border-left:4px solid var(--k);background:var(--sp-soft);background:color-mix(in srgb,var(--k) 17%,var(--sp-bg));color:var(--sp-text);border-radius:6px;padding:4px 6px;margin:0 0 4px;font-size:.82em;line-height:1.3;overflow:hidden}
.chip.verhuur{--k:var(--sp-verhuur)}
.chip:hover{background:color-mix(in srgb,var(--k) 28%,var(--sp-bg))}
.chip .time{font-variant-numeric:tabular-nums;color:var(--sp-muted);display:block;font-size:.92em}
.chip .what{font-weight:500}
.chip .rep{margin-left:4px;color:var(--sp-muted)}
.chip.live{box-shadow:inset 0 0 0 2px var(--k)}
.chip.live .time::after{content:" · nu";color:var(--k);font-weight:600}
.hours{position:relative;height:1.4em}
.hours span{position:absolute;padding-left:4px;font-size:.8em;font-variant-numeric:tabular-nums}
.timeline{position:relative;cursor:pointer;min-height:38px;background-image:linear-gradient(to right,var(--sp-line) 1px,transparent 1px);background-size:var(--hour) 100%}
.timeline .chip{position:absolute;height:32px;margin:0;white-space:nowrap;text-overflow:ellipsis;display:flex;align-items:center;gap:6px}
.timeline .chip .time{display:inline;font-size:1em;order:2;white-space:nowrap}
.timeline .chip .what{order:1;flex:none}
.timeline .chip .rep{order:3}
.chip.mini .rep{display:none}
.nowline{position:absolute;top:-6px;bottom:-6px;width:2px;background:var(--sp-error);z-index:1;pointer-events:none}
.mhead,.mgrid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr))}
.mhead span{font-size:.8em;color:var(--sp-muted);padding:4px 6px}
.mgrid{border-top:1px solid var(--sp-line);border-left:1px solid var(--sp-line)}
.mcell{min-height:7em;border-right:1px solid var(--sp-line);border-bottom:1px solid var(--sp-line);padding:4px;cursor:pointer;min-width:0}
.mcell:hover{background:var(--sp-soft)}
.mcell.other{background:color-mix(in srgb,var(--sp-soft) 60%,transparent)}
.mcell.other .mday{color:var(--sp-muted)}
.mday{border:0;background:transparent;cursor:pointer;font-weight:600;padding:1px 7px;border-radius:999px;margin-bottom:2px}
.mcell.today .mday{background:var(--sp-accent);color:var(--sp-on-accent)}
.chip.mini{padding:2px 5px;margin-bottom:3px;white-space:nowrap;text-overflow:ellipsis}
.chip.mini .time{display:inline;margin-right:3px}
.more{border:0;background:transparent;color:var(--sp-accent);cursor:pointer;font-size:.8em;padding:0 4px}
.month.compact .mcell{min-height:3.6em;text-align:center;padding:3px 1px}
.dots{display:flex;gap:3px;justify-content:center;flex-wrap:wrap}
.dots i{width:7px;height:7px;border-radius:50%;background:var(--sp-opkomst)}
.dots i.verhuur{background:var(--sp-verhuur)}
.agenda{list-style:none;margin:0;padding:0}
.aday{padding:8px 0;border-bottom:1px solid var(--sp-line)}
.aday h3{display:flex;align-items:center;gap:8px;margin:0 0 6px;font-size:1em}
.aday h3 .dayhead{padding:2px 0;font-weight:600}
.badge{font-size:.72em;background:var(--sp-accent);color:var(--sp-on-accent);padding:1px 8px;border-radius:999px;font-weight:500}
.chip.arow{padding:8px 10px;font-size:.92em}
.arow .where{display:block;font-size:.9em;color:var(--sp-muted)}
.add-row{border:0;background:transparent;color:var(--sp-accent);cursor:pointer;padding:4px 0;font-size:.9em}
.empty{margin:2px 0 4px;font-size:.9em}
.footnote{font-size:.8em;margin:10px 0 0}
.loading,.failed{padding:24px 0;text-align:center}
dialog{border:0;padding:0;background:var(--sp-bg);color:var(--sp-text);border-radius:16px;width:min(560px,calc(100vw - 32px));max-height:calc(100vh - 48px);box-shadow:0 18px 50px rgba(0,0,0,.35);overflow:hidden}
dialog::backdrop{background:rgba(0,0,0,.45)}
.dlg-wrap{display:flex;flex-direction:column;max-height:calc(100vh - 48px);margin:0}
.dlg-head{display:flex;align-items:center;gap:10px;padding:16px 14px 8px 20px}
.dlg-head h2{margin:0;font-size:1.2em;flex:1;min-width:0;overflow-wrap:anywhere}
.dlg-body{padding:4px 20px 14px;overflow:auto}
.dlg-alert{margin:0 20px 12px;padding:8px 12px;border-radius:8px;border-left:4px solid var(--sp-ok);background:color-mix(in srgb,var(--sp-ok) 12%,var(--sp-bg))}
.dlg-alert.error{border-color:var(--sp-error);background:color-mix(in srgb,var(--sp-error) 12%,var(--sp-bg))}
.dlg-alert.warn{border-color:var(--sp-warn);background:color-mix(in srgb,var(--sp-warn) 16%,var(--sp-bg))}
.dlg-foot{justify-content:flex-end;padding:12px 20px 16px;border-top:1px solid var(--sp-line)}
.dlg-foot .spacer{flex:1}
dialog.busy{cursor:progress}
@media (max-width:600px){dialog{width:100vw;max-width:100vw;height:100%;max-height:100%;border-radius:0}.dlg-wrap{height:100%;max-height:100%}.dlg-body{flex:1}}
.pill{--k:var(--sp-opkomst);font-size:.75em;font-weight:600;padding:2px 9px;border-radius:999px;background:color-mix(in srgb,var(--k) 20%,var(--sp-bg));border:1px solid color-mix(in srgb,var(--k) 55%,transparent);white-space:nowrap}
.pill.verhuur{--k:var(--sp-verhuur)}
.meta{display:grid;grid-template-columns:auto 1fr;gap:6px 16px;margin:4px 0 16px}
.meta dt{color:var(--sp-muted)}
.meta dd{margin:0}
.rooms-list{list-style:none;margin:0;padding:0;border-top:1px solid var(--sp-line)}
.rooms-list li{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 0;border-bottom:1px solid var(--sp-line);flex-wrap:wrap}
.rooms-list .info{display:flex;flex-direction:column;gap:2px;min-width:0}
.rooms-list .info span{font-size:.88em}
h3.section{font-size:.9em;margin:18px 0 6px;color:var(--sp-muted);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.fields{display:grid;gap:14px}
.field{display:grid;gap:5px}
.field>span,.legend{font-size:.88em;color:var(--sp-muted);font-weight:500}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:480px){.pair{grid-template-columns:1fr}}
input,select{font:inherit;color:var(--sp-text);background:var(--sp-bg);border:1px solid var(--sp-line);border-radius:8px;padding:.55em .65em;width:100%;min-width:0}
input:focus,select:focus{outline:2px solid color-mix(in srgb,var(--sp-accent) 55%,transparent);outline-offset:0;border-color:var(--sp-accent)}
input:disabled{opacity:.45}
.choice{display:inline-flex;border:1px solid var(--sp-line);border-radius:8px;overflow:hidden;width:max-content;max-width:100%;position:relative}
.choice label{display:flex;align-items:center;cursor:pointer;padding:.45em .95em}
.choice label+label{border-left:1px solid var(--sp-line)}
.choice input{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}
.choice label:has(input:checked){background:color-mix(in srgb,var(--sp-accent) 16%,transparent);color:var(--sp-accent);font-weight:600}
.choice label:has(input:focus-visible){outline:2px solid var(--sp-accent);outline-offset:-2px}
.hint{font-size:.82em;color:var(--sp-muted);margin:0}
.room-pick{display:grid;border:1px solid var(--sp-line);border-radius:10px;padding:4px 12px}
.room-option{display:grid;grid-template-columns:minmax(0,1fr) 5em auto;align-items:center;gap:6px 8px;padding:6px 0}
.room-option+.room-option{border-top:1px solid var(--sp-line)}
.room-option label{display:flex;align-items:center;gap:8px;cursor:pointer;overflow-wrap:anywhere}
.room-extra{grid-column:1/-1;display:flex;align-items:center;justify-content:space-between;gap:4px 8px;flex-wrap:wrap;padding:0 0 2px 26px;font-size:.88em;color:var(--sp-muted)}
.room-extra input{width:5em;font-variant-numeric:tabular-nums}
.room-extra output{margin-left:auto;color:var(--sp-text);font-variant-numeric:tabular-nums}
@media(max-width:420px){.room-extra{padding-left:0}}
.room-pick input[type=checkbox]{width:18px;height:18px;margin:0}
.room-pick input[type=number]{padding:.35em .5em}
.check{margin:0 auto 0 0;font-size:.88em;flex:1 1 220px;min-width:0;overflow-wrap:anywhere}
.check.info{flex-basis:100%;border-left:3px solid var(--sp-accent);padding-left:9px;max-height:20vh;overflow:auto}
.check.ok{color:var(--sp-ok)}
.check.ok::before{content:"✓ "}
.check.warn{color:var(--sp-error)}
.check.warn::before{content:"⚠ "}
.scope{display:grid;gap:8px}
.scope label{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--sp-line);border-radius:10px;padding:10px 12px;cursor:pointer}
.scope label:has(input:checked){border-color:var(--sp-accent);background:color-mix(in srgb,var(--sp-accent) 8%,transparent)}
.scope input{width:auto;margin-top:3px}
.scope small{display:block;color:var(--sp-muted)}
[hidden]{display:none!important}
`;

class ScoutingPlanner extends HTMLElement {
  static getStubConfig() {
    return {};
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.config = {};
    this.view = "week";
    this.followToday = true;
    this.seq = 0;
    this.checkSeq = 0;
    this.narrow = false;
    const root = this.shadowRoot;
    root.addEventListener("click", (ev) => this.onClick(ev).catch((err) => this.fail(err)));
    root.addEventListener("submit", (ev) => {
      ev.preventDefault();
      this.onSubmit(ev.target).catch((err) => this.fail(err));
    });
    root.addEventListener("change", (ev) => this.onChange(ev));
    root.addEventListener("input", (ev) => {
      const form = ev.target.form;
      if (form?.dataset.form === "booking" && !["checkbox", "radio"].includes(ev.target.type)) {
        if (ev.target.name === "end" || ev.target.name.startsWith("extra_")) this.syncRoomEnds(form);
        this.scheduleCheck(form);
      }
    });
    this.resizer = new ResizeObserver(([entry]) => {
      const narrow = entry.contentRect.width < 560;
      if (narrow !== this.narrow) {
        this.narrow = narrow;
        this.renderBody();
      }
    });
  }

  setConfig(config) {
    if (config.view && !["day", "week", "month"].includes(config.view))
      throw new Error("view moet day, week of month zijn.");
    if (config.rooms && !Array.isArray(config.rooms))
      throw new Error("rooms moet een lijst met ruimtenamen zijn.");
    this.config = config || {};
    this.view = this.config.view || "week";
    if (this.data) this.refresh();
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 6 };
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.focusDay) this.focusDay = this.today();
    if (this.isConnected) this.start();
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    this.resizer.observe(this);
    if (this._hass) this.start();
  }

  disconnectedCallback() {
    this.resizer.disconnect();
    this.started = false;
    this.seq++;
    clearInterval(this.poll);
    this.poll = null;
    const unsub = this.unsub;
    this.unsub = null;
    if (unsub) unsub.then((stop) => stop()).catch(() => {});
  }

  start() {
    if (this.started) return;
    this.started = true;
    if (!this.dialog) this.renderShell();
    this.refresh();
    this.subscribe();
  }

  // Live updates: HA meldt elke herberekening; bij een nieuwe planningsversie laden we opnieuw.
  async subscribe() {
    try {
      this.unsub = this._hass.connection.subscribeMessage((msg) => this.onPush(msg), {
        type: "scouting_planner/subscribe",
      });
      await this.unsub;
    } catch (err) {
      this.unsub = null;
      if (!this.poll) this.poll = setInterval(() => this.started && this.refresh(), 60000);
    }
  }

  onPush(msg) {
    if (this.followToday && this.focusDay !== this.today()) {
      this.focusDay = this.today();
      this.refresh();
      return;
    }
    if (!this.data) return;
    if (msg.version !== this.data.version) {
      this.refresh();
      return;
    }
    const switched = typeof msg.control === "boolean" && this.data.control !== msg.control;
    if (switched) this.data.control = msg.control;
    this.data.status = msg.status;
    if (switched || this.dlg?.mode === "detail") this.syncDialog();
    const active = this.shadowRoot.activeElement;
    if (switched || !active || !this.body.contains(active)) this.renderBody();
  }

  today() {
    return wallTime(Date.now() / 1000, this._hass.config.time_zone).slice(0, 10);
  }

  now() {
    return Date.now() / 1000;
  }

  local(t) {
    return wallTime(t, this.data.timezone);
  }

  range() {
    if (this.view === "day") return { first: this.focusDay, days: 1 };
    if (this.view === "week") return { first: mondayOf(this.focusDay), days: 7 };
    const start = monthStart(this.focusDay);
    const first = mondayOf(start);
    const last = addDays(addMonths(start, 1), -1);
    return { first, days: daysBetween(first, addDays(mondayOf(last), 6)) + 1 };
  }

  inRange(d) {
    return this.first <= d && d < addDays(this.first, this.days);
  }

  async refresh() {
    const seq = ++this.seq;
    const { first, days } = this.range();
    const view = this.view;
    try {
      const data = await this._hass.callWS({ type: "scouting_planner/view", start: first, days });
      if (seq !== this.seq) return;
      Object.assign(this, { data, first, days, shown: view });
      this.renderToolbar();
      this.renderBody();
      this.syncDialog();
    } catch (err) {
      if (seq !== this.seq) return;
      if (this.data) this.toast(message(err), "error");
      else
        this.body.innerHTML = flat(
          html`<div class="failed"><p>Ruimteplanner laden mislukt: ${message(err)}</p><button type="button" class="btn" data-action="reload">Opnieuw laden</button></div>`,
        );
    }
  }

  // ---------- opbouw ----------
  renderShell() {
    this.shadowRoot.innerHTML = flat(html`<style>${raw(STYLE)}</style>
<ha-card>
  <div class="head">
    <h2 class="title"></h2>
    <div class="head-actions">
      <button type="button" class="btn" data-action="rooms">Ruimtes</button>
      <button type="button" class="btn primary" data-action="new">+ Nieuwe boeking</button>
    </div>
  </div>
  <div class="toolbar">
    <div class="nav">
      <button type="button" class="btn icon" data-action="prev" aria-label="Vorige">‹</button>
      <button type="button" class="btn" data-action="today">Vandaag</button>
      <button type="button" class="btn icon" data-action="next" aria-label="Volgende">›</button>
      <button type="button" class="period" data-action="pick" title="Kies een datum"></button>
      <input type="date" class="jump" name="jump" tabindex="-1" aria-hidden="true">
    </div>
    <div class="seg" role="group" aria-label="Weergave">
      <button type="button" data-action="view" data-view="day">Dag</button>
      <button type="button" data-action="view" data-view="week">Week</button>
      <button type="button" data-action="view" data-view="month">Maand</button>
    </div>
  </div>
  <div class="toast" role="status" aria-live="polite" hidden></div>
  <div class="body"><p class="loading muted">Planner laden…</p></div>
</ha-card>
<dialog aria-labelledby="dlg-title"></dialog>`);
    this.body = this.shadowRoot.querySelector(".body");
    this.dialog = this.shadowRoot.querySelector("dialog");
    this.dialog.addEventListener("close", () => {
      this.dlg = null;
      this.dialog.innerHTML = "";
    });
    this.dialog.addEventListener("click", (ev) => {
      if (ev.target === this.dialog) this.closeDialog();
    });
    this.renderToolbar();
  }

  renderToolbar() {
    const root = this.shadowRoot;
    root.querySelector(".title").textContent = this.config.title ?? "Ruimteplanner";
    root.querySelector(".period").textContent = this.periodLabel();
    root.querySelector(".jump").value = this.focusDay || "";
    for (const b of root.querySelectorAll("[data-action=view]"))
      b.setAttribute("aria-pressed", String(b.dataset.view === this.view));
  }

  periodLabel() {
    const d = this.focusDay;
    if (!d) return "";
    if (this.view === "day") return cap(longDay(d)) + " " + d.slice(0, 4);
    if (this.view === "month") return cap(dayText(d, { month: "long", year: "numeric" }));
    const a = mondayOf(d);
    const b = addDays(a, 6);
    const from = a.slice(5, 7) === b.slice(5, 7) ? Number(a.slice(8)) : dayText(a, { day: "numeric", month: "short" });
    return `${from} – ${dayText(b, { day: "numeric", month: "short", year: "numeric" })} · week ${isoWeek(a)}`;
  }

  rooms() {
    const filter = (this.config.rooms || []).map((x) => String(x).toLowerCase());
    return Object.entries(this.data.rooms).filter(
      ([id, room]) =>
        (!room.archived || this.data.events.some((e) => id in e.rooms)) &&
        (!filter.length || filter.includes(id.toLowerCase()) || filter.includes(room.name.toLowerCase())),
    );
  }

  lastEnd(e) {
    return Math.max(...Object.values(e.ends));
  }

  roomsOnDay(e, visible, date) {
    return Object.keys(e.rooms)
      .filter((r) => visible.has(r) && this.onDay(e, e.ends[r], date))
      .sort((a, b) => e.ends[b] - e.ends[a]);
  }

  // Dagen waarop een boeking in week, maand en agenda staat. Een korte nacht
  // (bijvoorbeeld 17:00–00:30) blijft bij de eerste dag.
  span(e, end) {
    const first = this.local(e.start).slice(0, 10);
    let last = this.local(end - 1).slice(0, 10);
    if (last > first && end - e.start < 18 * 3600 && this.local(end).slice(11) <= "06:00")
      last = addDays(last, -1);
    return [first, last];
  }

  onDay(e, end, d) {
    const [a, b] = this.span(e, end);
    return a <= d && d <= b;
  }

  timeText(e, end, d, compact = false) {
    const [a, b] = this.span(e, end);
    const s = this.local(e.start).slice(11);
    const t = this.local(end).slice(11);
    if (a === b) return compact ? s : `${s}–${t}`;
    if (d === a) return compact ? s : `vanaf ${s}`;
    if (d === b) return `tot ${t}`;
    return "hele dag";
  }

  chip(e, room, text, extra = "", style = "", day = null) {
    const end = room ? e.ends[room] : this.lastEnd(e);
    const live = e.start <= this.now() && this.now() < end && (!day || day === this.today());
    const where = Object.keys(e.rooms)
      .map((r) => this.data.rooms[r]?.name)
      .join(", ");
    const repetition = recurring(e) ? repeatLabel(e) : "";
    return html`<button type="button" class="chip ${e.kind} ${live ? "live" : ""} ${extra}" style="${style}" data-action="detail" data-id="${e.id}" data-key="${e.key}" data-room="${room || ""}" title="${text} ${e.title} · ${where}${repetition ? " · " + repetition : ""}"><span class="time">${text}</span> <span class="what">${e.title}</span>${repetition ? html`<span class="rep" aria-label="${repetition}">↻</span>` : ""}</button>`;
  }

  roomHead(r, room) {
    const st = this.data.status?.[r];
    if (room.archived) return html`<span class="rname">${room.name}</span><span class="rstat">buiten gebruik</span>`;
    return html`<span class="rname">${room.name}</span>${
      st
        ? html`<span class="rstat ${st.mode}" title="${[st.error, st.warning, st.actual != null ? "Thermostaat " + degrees(st.actual) : ""].filter(Boolean).join(" · ")}"><span class="dot"></span>${degrees(st.target)} · ${st.mode}${st.error || st.warning ? html` <span class="warn" aria-label="${st.error || st.warning}">⚠</span>` : ""}</span>`
        : ""
    }`;
  }

  renderBody() {
    if (!this.body || !this.data) return;
    if (this.clientWidth) this.narrow = this.clientWidth < 560;
    const wrap = this.body.querySelector(".wrap");
    const scroll = wrap && [wrap.scrollLeft, wrap.scrollTop];
    const dates = Array.from({ length: this.days }, (_, i) => addDays(this.first, i));
    const content =
      this.shown === "month"
        ? this.renderMonth(dates)
        : this.narrow
          ? this.renderAgenda(dates)
          : this.shown === "day"
            ? this.renderDay(dates[0])
            : this.renderWeek(dates);
    this.body.innerHTML = flat(
      html`${content}${this.data.control ? "" : html`<p class="footnote muted">Simulatie: de planner berekent doeltemperaturen maar stuurt geen thermostaten aan.</p>`}`,
    );
    for (const [id, st] of Object.entries(this.data.status || {})) {
      if (!st.error && !st.warning) continue;
      const notice = document.createElement("p");
      notice.className = "footnote warn";
      notice.textContent = [this.data.rooms[id]?.name, st.error, st.warning,
        st.actual != null ? "Thermostaat " + degrees(st.actual) : ""].filter(Boolean).join(" · ");
      this.body.append(notice);
    }
    const next = this.body.querySelector(".wrap");
    if (next && scroll) [next.scrollLeft, next.scrollTop] = scroll;
  }

  noRooms() {
    return html`<p class="muted">Nog geen ruimtes. Kies <strong>Ruimtes</strong> om er een toe te voegen.</p>`;
  }

  renderWeek(dates) {
    const rooms = this.rooms();
    if (!rooms.length) return this.noRooms();
    const today = this.today();
    return html`<div class="wrap"><table class="grid week"><colgroup><col class="rcol">${dates.map(() => html`<col>`)}</colgroup>
<thead><tr><th scope="col" class="corner">Ruimte</th>${dates.map(
      (d) =>
        html`<th scope="col" class="${d === today ? "today" : ""}"><button type="button" class="dayhead" data-action="openDay" data-date="${d}" title="Dagweergave ${longDay(d)}"><span>${WEEKDAYS[weekday(d)]}</span><span class="dn">${Number(d.slice(8))}</span></button></th>`,
    )}</tr></thead>
<tbody>${rooms.map(
      ([r, room]) =>
        html`<tr><th scope="row">${this.roomHead(r, room)}</th>${dates.map((d) => {
          const list = this.data.events.filter((e) => r in e.rooms && this.onDay(e, e.ends[r], d));
          return html`<td class="${room.archived ? "" : "cell"} ${d === today ? "today" : ""}" ${room.archived ? "" : raw(`data-action="slot" data-room="${esc(r)}" data-date="${d}"`)}>${list.map((e) =>
            this.chip(e, r, this.timeText(e, e.ends[r], d), "", "", d),
          )}${room.archived ? "" : html`<button type="button" class="add" data-action="slot" data-room="${r}" data-date="${d}" aria-label="Nieuwe boeking in ${room.name} op ${shortDay(d)}">+</button>`}</td>`;
        })}</tr>`,
    )}</tbody></table></div>`;
  }

  renderDay(d) {
    const rooms = this.rooms();
    if (!rooms.length) return this.noRooms();
    const minutes = (t) => {
      const s = this.local(t);
      const date = s.slice(0, 10);
      return date < d ? 0 : date > d ? 1440 : Number(s.slice(11, 13)) * 60 + Number(s.slice(14));
    };
    const rows = rooms.map(([r, room]) => {
      const list = this.data.events
        .filter((e) => r in e.rooms && this.local(e.start).slice(0, 10) <= d && this.local(e.ends[r] - 1).slice(0, 10) >= d)
        .map((e) => ({ e, x0: minutes(e.start), x1: minutes(e.ends[r]) }));
      return { r, room, list };
    });
    // Toon het gebruikelijke dagdeel (8–23 uur), uitgebreid tot de vroegste en laatste boeking.
    let h0 = 8;
    let h1 = 23;
    for (const { list } of rows)
      for (const { x0, x1 } of list) {
        h0 = Math.min(h0, Math.floor(x0 / 60));
        h1 = Math.max(h1, Math.ceil(x1 / 60));
      }
    const span = (h1 - h0) * 60;
    const pct = (m) => (((m - h0 * 60) / span) * 100).toFixed(3);
    const stepH = h1 - h0 > 16 ? 2 : 1;
    const hours = [];
    for (let h = h0; h < h1; h += stepH) hours.push(h);
    const today = this.today();
    const nowM = d === today ? minutes(this.now()) : null;
    const nowLine = nowM !== null && nowM >= h0 * 60 && nowM <= h1 * 60 ? html`<div class="nowline" style="left:${pct(nowM)}%"></div>` : "";
    return html`<div class="wrap"><table class="grid dayv"><colgroup><col class="rcol"><col></colgroup>
<thead><tr><th scope="col" class="corner">Ruimte</th><th scope="col"><div class="hours">${hours.map(
      (h) => html`<span style="left:${pct(h * 60)}%" title="${pad(h)}:00">${pad(h)}</span>`,
    )}</div></th></tr></thead>
<tbody>${rows.map(({ r, room, list }) => {
      const laneEnds = [];
      const blocks = list.map(({ e, x0, x1 }) => {
        let lane = laneEnds.findIndex((end) => end <= x0);
        if (lane === -1) lane = laneEnds.length;
        laneEnds[lane] = x1;
        const left = Math.max(x0, h0 * 60);
        const width = Math.max(10, x1 - left);
        return this.chip(
          e,
          r,
          this.timeText(e, e.ends[r], d),
          "",
          `left:${pct(left)}%;width:calc(${((width / span) * 100).toFixed(3)}% - 2px);top:${3 + lane * 35}px`,
          d,
        );
      });
      return html`<tr><th scope="row">${this.roomHead(r, room)}</th><td><div class="timeline" ${room.archived ? "" : raw(`data-action="slot" data-room="${esc(r)}" data-date="${d}"`)} data-h0="${h0}" data-h1="${h1}" style="--hour:calc(100% / ${h1 - h0});height:${Math.max(1, laneEnds.length) * 35 + 6}px">${nowLine}${blocks}</div></td></tr>`;
    })}</tbody></table></div>`;
  }

  renderMonth(dates) {
    const visible = new Set(this.rooms().map(([r]) => r));
    const month = this.focusDay.slice(0, 7);
    const today = this.today();
    const compact = this.narrow;
    return html`<div class="month ${compact ? "compact" : ""}"><div class="mhead">${WEEKDAYS.map((w) => html`<span>${w}</span>`)}</div><div class="mgrid">${dates.map((d) => {
      const list = this.data.events.map((e) => ({ e, room: this.roomsOnDay(e, visible, d)[0] }))
        .filter(({ room }) => room);
      const limit = 3;
      const shown = list.length > limit + 1 ? list.slice(0, limit) : list;
      return html`<div class="mcell ${d.slice(0, 7) !== month ? "other" : ""} ${d === today ? "today" : ""}" data-action="openDay" data-date="${d}"><button type="button" class="mday" data-action="openDay" data-date="${d}" aria-label="${longDay(d)}${list.length ? `, ${list.length} boekingen` : ""}">${Number(d.slice(8))}</button>${
        compact
          ? html`<span class="dots">${list.slice(0, 4).map(({ e }) => html`<i class="${e.kind}"></i>`)}</span>`
          : html`${shown.map(({ e, room }) =>
              this.chip(e, room, this.timeText(e, e.ends[room], d, true), "mini", "", d),
            )}${list.length > shown.length ? html`<button type="button" class="more" data-action="openDay" data-date="${d}">+${list.length - shown.length} meer</button>` : ""}`
      }</div>`;
    })}</div></div>`;
  }

  renderAgenda(dates) {
    const visible = new Set(this.rooms().map(([r]) => r));
    if (!visible.size) return this.noRooms();
    const today = this.today();
    return html`<ol class="agenda">${dates.map((d) => {
      const list = this.data.events.map((e) => ({ e, rooms: this.roomsOnDay(e, visible, d) }))
        .filter(({ rooms }) => rooms.length);
      const past = d < today;
      // Lege dagen uit het verleden houden vandaag niet langer onderaan het scherm.
      if (past && !list.length && dates.length > 1) return "";
      return html`<li class="aday"><h3><button type="button" class="dayhead" data-action="openDay" data-date="${d}">${cap(longDay(d))}</button>${d === today ? html`<span class="badge">vandaag</span>` : ""}</h3>${
        list.length
          ? list.map(({ e, rooms }) => {
              const end = e.ends[rooms[0]];
              const live = d === today && e.start <= this.now() && this.now() < end;
              const different = rooms.some((r) => e.ends[r] !== end);
              const where = rooms.map((r) => {
                const name = this.data.rooms[r].name;
                return different ? `${name} tot ${this.local(e.ends[r]).slice(11)}` : name;
              });
              return html`<button type="button" class="chip arow ${e.kind} ${live ? "live" : ""}" data-action="detail" data-id="${e.id}" data-key="${e.key}" data-room="${rooms[0]}"><span class="time">${this.timeText(e, end, d)}</span><span class="what">${e.title}${recurring(e) ? " ↻" : ""}</span><span class="where">${where.join(" · ")}</span></button>`;
            })
          : html`<p class="empty muted">Geen boekingen</p>`
      }${past ? "" : html`<button type="button" class="add-row" data-action="slot" data-date="${d}" data-room="">+ Boeking toevoegen</button>`}</li>`;
    })}</ol>`;
  }

  // ---------- interactie ----------
  async onClick(ev) {
    const el = ev.target.closest("[data-action]");
    if (!el) return;
    const action = el.dataset.action;
    const s = this.dlg;
    switch (action) {
      case "prev":
      case "next": {
        const n = action === "next" ? 1 : -1;
        this.followToday = false;
        this.focusDay =
          this.view === "day"
            ? addDays(this.focusDay, n)
            : this.view === "week"
              ? addDays(this.focusDay, 7 * n)
              : addMonths(this.focusDay, n);
        this.renderToolbar();
        return this.refresh();
      }
      case "today":
        this.followToday = true;
        this.focusDay = this.today();
        this.renderToolbar();
        return this.refresh();
      case "view":
        this.view = el.dataset.view;
        this.renderToolbar();
        return this.refresh();
      case "pick": {
        const input = this.shadowRoot.querySelector(".jump");
        try {
          input.showPicker();
        } catch {
          input.focus();
        }
        return;
      }
      case "reload":
        return this.refresh();
      case "openDay":
        this.focusDay = el.dataset.date;
        this.followToday = false;
        this.view = "day";
        this.renderToolbar();
        return this.refresh();
      case "detail":
        return this.openDetail(el.dataset.id, el.dataset.key, el.dataset.room);
      case "slot":
        return this.openSlot(el, ev);
      case "new":
        return this.openDialog({ mode: "booking", date: this.defaultDate() });
      case "rooms":
        return this.openDialog({ mode: "rooms" });
      case "close":
        return this.closeDialog();
      case "back":
        return this.openDialog(s.back);
      case "edit": {
        const e = this.find(s);
        if (recurring(e)) return this.openDialog({ mode: "scope", purpose: "edit", id: e.id, key: e.key, rev: e.rev, back: s });
        return this.openDialog({ mode: "booking", id: e.id, key: e.key, rev: e.rev, scope: "one", back: s });
      }
      case "cancel": {
        const e = this.find(s);
        if (recurring(e)) return this.openDialog({ mode: "scope", purpose: "cancel", id: e.id, key: e.key, rev: e.rev, back: s });
        return this.openDialog({
          mode: "confirm",
          title: "Boeking afzeggen",
          text: `‘${e.title}’ op ${shortDay(this.local(e.start).slice(0, 10))} afzeggen?`,
          action: "cancel",
          payload: { id: e.id, key: e.key, scope: "one", rev: e.rev },
          button: "Afzeggen",
          done: "Boeking afgezegd.",
          back: s,
        });
      }
      case "extend": {
        const e = this.find(s);
        const room = el.dataset.room;
        const result = await this.busy(() =>
          this.mutate("extend", { id: e.id, key: e.key, room, expected_end: e.ends[room] }),
        );
        const fresh = this.find(s);
        if (fresh) this.alert(`${this.data.rooms[room].name} verlengd tot ${this.local(fresh.ends[room]).slice(11)}.` + this.overlapNote(result));
        return;
      }
      case "release": {
        const e = this.find(s);
        const room = el.dataset.room;
        return this.openDialog({
          mode: "confirm",
          title: "Ruimte vrijgeven",
          text: `${this.data.rooms[room].name} nu vrijgeven? ‘${e.title}’ eindigt dan direct in deze ruimte.`,
          action: "release",
          payload: { id: e.id, key: e.key, room, expected_end: e.ends[room] },
          button: "Vrijgeven",
          done: "Ruimte vrijgegeven.",
          after: s,
          back: s,
        });
      }
      case "confirm": {
        await this.busy(() => this.mutate(s.action, s.payload));
        if (s.after) {
          this.openDialog(s.after);
          this.alert(s.done);
        } else {
          this.closeDialog();
          this.toast(s.done);
        }
        return;
      }
      case "room-add":
        return this.openDialog({ mode: "room", back: { mode: "rooms" } });
      case "room-edit":
        return this.openDialog({ mode: "room", id: el.dataset.room, rev: this.data.rooms[el.dataset.room].rev, back: { mode: "rooms" } });
      case "archive": {
        const room = this.data.rooms[el.dataset.room];
        return this.openDialog({
          mode: "confirm",
          title: "Buiten gebruik stellen",
          text: `${room.name} buiten gebruik stellen? Eerdere boekingen blijven zichtbaar en je kunt de ruimte later herstellen.`,
          action: "archive",
          payload: { id: el.dataset.room, rev: room.rev },
          button: "Buiten gebruik stellen",
          done: `${room.name} staat buiten gebruik.`,
          after: { mode: "rooms" },
          back: { mode: "rooms" },
        });
      }
    }
  }

  onChange(ev) {
    const t = ev.target;
    if (t.name === "jump") {
      if (t.value) {
        this.focusDay = t.value;
        this.followToday = false;
        this.renderToolbar();
        this.refresh();
      }
      return;
    }
    const form = t.form;
    if (form?.dataset.form === "room" && t.name === "climate") {
      const field = form.elements.idle;
      Object.assign(field, this.temperatureRange(t.value));
      const confirm = form.elements.handover;
      if (confirm) {
        confirm.closest("label").hidden = confirm.disabled = confirm.value === t.value;
        confirm.checked = false;
      }
    }
    if (form?.dataset.form !== "booking") return;
    if (t.name === "kind" && !this.dlg.id && !this.dlg.touchedRepeat) {
      form.elements.repeat.value = t.value === "opkomst" ? "weekly" : "once";
    }
    if (t.name === "repeat") {
      this.dlg.touchedRepeat = true;
    }
    if (t.name === "room") {
      const goal = form.elements["goal_" + t.value];
      goal.disabled = !t.checked;
      const extra = form.elements["extra_" + t.value];
      extra.disabled = !t.checked;
      extra.closest(".room-extra").hidden = !t.checked;
    }
    if (t.name === "start" && t.value) {
      form.elements.end.value = wallAdd(t.value, Number(form.dataset.duration) || 120);
    }
    if (t.name === "end" && t.value && form.elements.start.value) {
      const minutes = wallDiff(form.elements.start.value, t.value);
      if (minutes > 0) form.dataset.duration = minutes;
    }
    if (["kind", "repeat", "month_rule", "start", "end", "until"].includes(t.name)) this.syncRepeat(form);
    if (["room", "start", "end"].includes(t.name)) this.syncRoomEnds(form);
    this.syncEndHint(form);
    this.scheduleCheck(form);
  }

  async onSubmit(form) {
    if (form.dataset.form === "booking") return this.saveBooking(form);
    if (form.dataset.form === "room") return this.saveRoom(form);
    if (form.dataset.form === "scope") return this.chooseScope(form);
  }

  defaultDate() {
    if (this.view === "day") return this.focusDay;
    const today = this.today();
    return this.inRange(today) ? today : this.first || this.focusDay;
  }

  openSlot(el, ev) {
    const room = el.dataset.room;
    if (room && this.data.rooms[room]?.archived) return;
    let time = "19:00";
    if (el.classList.contains("timeline")) {
      const rect = el.getBoundingClientRect();
      const h0 = Number(el.dataset.h0);
      const h1 = Number(el.dataset.h1);
      let m = h0 * 60 + ((ev.clientX - rect.left) / rect.width) * (h1 - h0) * 60;
      m = Math.max(0, Math.min(22 * 60, Math.floor(m / 30) * 30));
      time = `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
    }
    return this.openDialog({ mode: "booking", room, date: el.dataset.date, time });
  }

  async mutate(action, payload, preview = false) {
    const result = await this._hass.callWS({ type: "scouting_planner/change", action, payload, preview });
    if (!preview) await this.refresh();
    return result;
  }

  async busy(task) {
    if (this.pending) throw new Error("Even geduld, de vorige actie loopt nog.");
    this.pending = true;
    const buttons = [...this.dialog.querySelectorAll("button:not(:disabled)")];
    buttons.forEach((b) => (b.disabled = true));
    this.dialog.classList.add("busy");
    try {
      return await task();
    } finally {
      this.pending = false;
      this.dialog.classList.remove("busy");
      buttons.forEach((b) => (b.disabled = false));
    }
  }

  fail(err) {
    if (this.dialog?.open) this.alert(message(err), "error");
    else this.toast(message(err), "error");
  }

  toast(text, kind = "ok") {
    const el = this.shadowRoot.querySelector(".toast");
    if (!el) return;
    el.textContent = text;
    el.className = "toast " + kind;
    el.hidden = false;
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => (el.hidden = true), kind === "error" ? 8000 : 3500);
  }

  alert(text, kind = "ok") {
    const el = this.dialog.querySelector(".dlg-alert");
    if (!el) return this.toast(text, kind);
    el.textContent = text;
    el.className = "dlg-alert " + kind;
    el.hidden = false;
  }

  // ---------- dialogen ----------
  find(s) {
    return this.data?.events.find((e) => e.id === s?.id && e.key === s?.key);
  }

  openDetail(id, key, room) {
    const e = this.find({ id, key });
    if (!e) return;
    return this.openDialog({ mode: "detail", id, key, room: room || Object.keys(e.rooms)[0] });
  }

  openDialog(state) {
    this.dlg = state;
    this.renderDialog();
    if (!this.dialog.open) this.dialog.showModal();
    (this.dialog.querySelector("[autofocus]") || this.dialog.querySelector(".dlg-head .btn")).focus();
  }

  closeDialog() {
    if (this.dialog?.open) this.dialog.close();
  }

  // Werk de inhoud bij na nieuwe gegevens, maar laat formulieren met invoer met rust.
  syncDialog() {
    if (this.dialog?.open && ["detail", "rooms"].includes(this.dlg?.mode)) this.renderDialog();
  }

  renderDialog() {
    const views = {
      detail: this.detailView,
      scope: this.scopeView,
      confirm: this.confirmView,
      booking: this.bookingView,
      rooms: this.roomsView,
      room: this.roomView,
    };
    this.dialog.innerHTML = flat(views[this.dlg.mode].call(this, this.dlg));
    if (this.dlg.mode === "booking") {
      const form = this.dialog.querySelector("form");
      this.syncRepeat(form);
      this.syncRoomEnds(form);
      this.syncEndHint(form);
      this.scheduleCheck(form);
    }
  }

  frame({ title, body, foot, pill = "", form = "" }) {
    const inner = html`<header class="dlg-head">${pill}<h2 id="dlg-title">${title}</h2><button type="button" class="btn icon ghost" data-action="close" aria-label="Sluiten">✕</button></header><div class="dlg-body">${body}</div><div class="dlg-alert" role="alert" hidden></div><footer class="dlg-foot">${foot}</footer>`;
    return form ? html`<form class="dlg-wrap" ${raw(form)}>${inner}</form>` : html`<div class="dlg-wrap">${inner}</div>`;
  }

  whenText(e) {
    const s = this.local(e.start);
    const end = this.lastEnd(e);
    const t = this.local(end);
    const startDay = s.slice(0, 10);
    if (startDay === this.local(end - 1).slice(0, 10) || this.span(e, end)[1] === startDay)
      return `${cap(longDay(startDay))} · ${s.slice(11)}–${t.slice(11)}`;
    return `${cap(shortDay(startDay))} ${s.slice(11)} – ${shortDay(t.slice(0, 10))} ${t.slice(11)}`;
  }

  detailView(s) {
    const e = this.find(s);
    const close = html`<button type="button" class="btn" data-action="close">Sluiten</button>`;
    if (!e)
      return this.frame({ title: "Boeking", body: html`<p>Deze boeking staat niet meer in de planning.</p>`, foot: close });
    const now = this.now();
    const startDay = this.local(e.start).slice(0, 10);
    const frequency = repeatOf(e);
    const repeat = (frequency === "weekly" ? `Elke ${WEEKDAY_NAMES[weekday(startDay)]}` : repeatLabel(e)) +
      (e.until ? " t/m " + dayText(e.until, { day: "numeric", month: "long", year: "numeric" }) : "");
    const rooms = Object.entries(e.rooms).map(([r, goal]) => {
      const end = e.ends[r];
      const active = e.start <= now && now < end;
      const endText = this.local(end).slice(0, 10) === startDay ? this.local(end).slice(11) : `${shortDay(this.local(end).slice(0, 10))} ${this.local(end).slice(11)}`;
      const planned = e.planned_ends?.[r] ?? e.end;
      const note = end > planned ? " (verlengd)" : end < planned ? " (vrijgegeven)" : "";
      const limit = end + 1800 - planned > MAX_EXTENSION;
      return html`<li><div class="info"><strong>${this.data.rooms[r]?.name ?? r}</strong><span class="muted">${degrees(goal)} · tot ${endText}${note}</span></div>${
        active
          ? html`<div class="row-actions"><button type="button" class="btn" data-action="extend" data-room="${r}" ${limit ? "disabled" : ""} title="${limit ? "Maximaal 12 uur verlengen" : `Verleng tot ${this.local(end + 1800).slice(11)}`}">+30 min</button><button type="button" class="btn danger" data-action="release" data-room="${r}">Vrijgeven</button></div>`
          : ""
      }</li>`;
    });
    const future = e.start > now;
    const past = this.lastEnd(e) <= now;
    const foot = future
      ? html`<button type="button" class="btn danger" data-action="cancel">Afzeggen…</button><span class="spacer"></span>${close}<button type="button" class="btn primary" data-action="edit" autofocus>Wijzigen…</button>`
      : html`<span class="hint">${past ? "Deze boeking is afgelopen." : "Een lopende boeking kun je per ruimte verlengen of vrijgeven."}</span><span class="spacer"></span>${close}`;
    return this.frame({
      title: e.title,
      pill: html`<span class="pill ${e.kind}">${e.kind === "verhuur" ? "Verhuur" : "Opkomst"}</span>`,
      body: html`${!this.data.control && !future && !past ? html`<p class="hint">Simulatie · verlengen en vrijgeven veranderen alleen de planning.</p>` : ""}<dl class="meta"><dt>Wanneer</dt><dd>${this.whenText(e)}</dd><dt>Herhaling</dt><dd>${repeat}</dd>${e.owner_name ? html`<dt>Aangemaakt door</dt><dd>${e.owner_name}</dd>` : ""}</dl><h3 class="section">Ruimtes</h3><ul class="rooms-list">${rooms}</ul>`,
      foot,
    });
  }

  scopeView(s) {
    const e = this.find(s);
    if (!e) return this.detailView(s);
    const day = shortDay(this.local(e.start).slice(0, 10));
    const edit = s.purpose === "edit";
    const options = edit
      ? [
          ["one", `Alleen ${day}`, "De overige boekingen in de reeks blijven staan."],
          ["future", `${cap(day)} en volgende boekingen`, "Eerdere boekingen en losse uitzonderingen blijven behouden."],
        ]
      : [
          ["one", `Alleen ${day} afzeggen`, "De volgende boekingen in de reeks blijven staan."],
          ["future", `Reeks vanaf ${day} stoppen`, "Deze en alle volgende boekingen in de reeks vervallen."],
        ];
    return this.frame({
      title: edit ? `‘${e.title}’ wijzigen` : `‘${e.title}’ afzeggen`,
      form: 'data-form="scope"',
      body: html`<div class="scope">${options.map(
        ([value, label, help], i) =>
          html`<label><input type="radio" name="scope" value="${value}" ${i === 0 ? "checked autofocus" : ""}><span>${label}<small>${help}</small></span></label>`,
      )}</div>`,
      foot: html`<button type="button" class="btn" data-action="back">Terug</button><button type="submit" class="btn primary ${edit ? "" : "danger"}">${edit ? "Verder" : "Afzeggen"}</button>`,
    });
  }

  async chooseScope(form) {
    const s = this.dlg;
    const e = this.find(s);
    if (!e || s.rev !== e.rev) return this.alert("De reeks is gewijzigd. Open de boeking opnieuw.", "warn");
    const scope = new FormData(form).get("scope");
    if (s.purpose === "edit") return this.openDialog({ mode: "booking", id: e.id, key: e.key, rev: e.rev, scope, back: s.back });
    await this.busy(() => this.mutate("cancel", { id: e.id, key: e.key, scope, rev: s.rev }));
    this.closeDialog();
    this.toast(scope === "future" ? "Reeks gestopt." : "Opkomst afgezegd.");
  }

  confirmView(s) {
    return this.frame({
      title: s.title,
      body: html`<p>${s.text}</p>`,
      foot: html`<button type="button" class="btn" data-action="back">Terug</button><button type="button" class="btn primary danger" data-action="confirm" autofocus>${s.button}</button>`,
    });
  }

  temperatureRange(entity) {
    const attrs = this._hass.states?.[entity]?.attributes || {};
    return { min: Math.max(5, attrs.min_temp ?? 5), max: Math.min(30, attrs.max_temp ?? 30),
             step: attrs.target_temp_step || 0.5 };
  }

  bookingView(s) {
    const e = s.id ? this.find(s) : null;
    if (s.id && !e) return this.detailView(s);
    const kind = e?.kind ?? "opkomst";
    const start = e ? this.local(e.start) : `${s.date}T${s.time || "19:00"}`;
    const end = e ? this.local(e.end) : wallAdd(start, 120);
    const goals = e ? e.rooms : s.room ? { [s.room]: 18 } : {};
    const rooms = Object.entries(this.data.rooms).filter(([, r]) => !r.archived);
    const title = !e
      ? "Nieuwe boeking"
      : s.scope === "future"
        ? `‘${e.title}’: deze en volgende`
        : `‘${e.title}’: alleen ${shortDay(start.slice(0, 10))}`;
    const choice = (name, options, value) =>
      html`<div class="choice" role="radiogroup">${options.map(
        ([v, label]) => html`<label><input type="radio" name="${name}" value="${v}" ${v === value ? "checked" : ""}>${label}</label>`,
      )}</div>`;
    const preset = kind === "opkomst" ? "weekly" : "once";
    const repeat = !e
      ? html`<div class="field">
<label class="field"><span>Herhaling</span><select name="repeat" aria-describedby="sp-next-dates">${Object.entries(REPEAT_LABELS).map(
          ([value, label]) => html`<option value="${value}" ${value === preset ? "selected" : ""}>${label}</option>`,
        )}</select></label>
<label class="field month-field" hidden><span>Maandelijks op</span><select name="month_rule" aria-describedby="sp-next-dates"></select></label>
<small class="hint" id="sp-next-dates" aria-live="polite" hidden></small>
<small class="hint" id="sp-repeat-hint" hidden>In kortere maanden valt de boeking op de laatste dag van de maand.</small>
</div>
<label class="field until-field"><span>Laatste datum (optioneel)</span><input type="date" name="until" min="${start.slice(0, 10)}"></label>`
      : s.scope === "future"
        ? html`<label class="field"><span>Laatste datum van de reeks (leeg = geen einde)</span><input type="date" name="until" value="${e.until || ""}" min="${start.slice(0, 10)}"></label>`
        : "";
    return this.frame({
      title,
      form: `data-form="booking" data-duration="${wallDiff(start, end)}"`,
      body: html`<div class="fields">
<label class="field"><span>Naam van de activiteit</span><input name="title" required maxlength="100" value="${e?.title ?? ""}" placeholder="Welpen of Verhuur externe scouting" autofocus></label>
<div class="field"><span>Soort</span>${choice("kind", [["opkomst", "Opkomst"], ["verhuur", "Verhuur"]], kind)}</div>
<div class="pair"><label class="field"><span>Begin</span><input type="datetime-local" name="start" required value="${start}"></label>
<label class="field"><span>Einde</span><input type="datetime-local" name="end" required value="${end}"></label></div>
<p class="hint end-hint" hidden></p>
${repeat}
<div class="field"><span class="legend">Ruimtes, temperatuur en extra tijd</span><div class="room-pick">${
        rooms.length
          ? rooms.map(([id, r]) => {
              const selected = id in goals;
              const { min, max, step } = this.temperatureRange(r.climate);
              return html`<div class="room-option">
<label><input type="checkbox" name="room" value="${id}" ${selected ? "checked" : ""}>${r.name}</label>
<input type="number" name="goal_${id}" value="${goals[id] ?? Math.max(min, Math.min(max, 18))}" min="${min}" max="${max}" step="${step}" required aria-label="Temperatuur ${r.name}" ${selected ? "" : "disabled"}><span class="muted">°C</span>
<div class="room-extra" ${selected ? "" : "hidden"}>
<label>Extra tijd <input type="number" inputmode="numeric" name="extra_${id}" value="${e?.extra_minutes?.[id] ?? ""}" placeholder="0" min="0" max="720" step="1" aria-label="Extra tijd ${r.name} in minuten" ${selected ? "" : "disabled"}> min</label>
<output aria-label="Eindtijd ${r.name}"></output>
</div></div>`;
            })
          : html`<p class="muted">Voeg eerst een ruimte toe.</p>`
      }</div></div>
</div>`,
      foot: html`<p class="check" aria-live="polite"></p>${s.back ? html`<button type="button" class="btn" data-action="back">Terug</button>` : html`<button type="button" class="btn" data-action="close">Annuleren</button>`}<button type="submit" class="btn primary">Opslaan</button>`,
    });
  }

  syncRepeat(form) {
    const { start, end, until, repeat, month_rule: rule } = form.elements;
    const date = start.value.slice(0, 10);
    if (until) until.min = date;
    if (!repeat) return;
    const once = repeat.value === "once";
    const monthly = repeat.value === "monthly" && !!date;
    form.querySelector(".until-field").hidden = once;
    until.disabled = once;
    form.querySelector(".month-field").hidden = !monthly;
    rule.disabled = !monthly;
    if (monthly && rule.dataset.date !== date) {
      const previous = rule.value;
      const choices = monthChoices(date);
      rule.replaceChildren(...Object.entries(choices).map(([key, label]) => new Option(label, key)));
      if (previous in choices) rule.value = previous;
      else if (previous) rule.value = "weekday" in choices ? "weekday" : "last";
      rule.dataset.date = date;
    }
    form.querySelector("#sp-repeat-hint").hidden = !monthly || rule.value !== "date" || Number(date.slice(8)) <= 28;
    const preview = form.querySelector("#sp-next-dates");
    preview.hidden = once || !date;
    if (preview.hidden) return;
    const dates = nextDates(start.value, end.value, repeat.value, rule.value, until.value, this.data.timezone);
    const formatted = dates.map((d) => {
      const year = d.slice(0, 4) === date.slice(0, 4) ? "" : " " + d.slice(0, 4);
      return (shortDay(d) + year).replaceAll(" ", "\u00a0");
    });
    preview.textContent = dates.length ? "Hierna · " + formatted.join(" · ") : "Geen herhalingen vóór of op de laatste datum.";
  }

  syncRoomEnds(form) {
    const end = form.elements.end.value;
    const start = form.elements.start.value.slice(0, 10);
    const base = end ? localTimestamp(end, this.data.timezone) : null;
    for (const row of form.querySelectorAll(".room-extra:not([hidden])")) {
      const input = row.querySelector("input");
      const output = row.querySelector("output");
      if (base === null || !input.validity.valid) {
        output.value = "";
        continue;
      }
      const until = this.local(base + Number(input.value) * 60);
      const date = until.slice(0, 10);
      const day = date === start ? "" : shortDay(date) + " ";
      output.value = `tot ${day}${until.slice(11)}`;
    }
  }

  syncEndHint(form) {
    const hint = form.querySelector(".end-hint");
    const start = form.elements.start.value;
    const end = form.elements.end.value;
    const other = start && end && end.slice(0, 10) !== start.slice(0, 10);
    hint.hidden = !other;
    if (other) hint.textContent = `Eindigt op ${longDay(end.slice(0, 10))}.`;
  }

  bookingPayload(form) {
    const f = new FormData(form);
    const s = this.dlg;
    const rooms = f.getAll("room");
    const p = {
      title: String(f.get("title") || "").trim(),
      kind: f.get("kind"),
      start: f.get("start"),
      end: f.get("end"),
      rooms: Object.fromEntries(rooms.map((id) => [id, Number(f.get("goal_" + id))])),
      extra_minutes: Object.fromEntries(rooms
        .map((id) => [id, Number(f.get("extra_" + id))])
        .filter(([, minutes]) => minutes !== 0)),
    };
    if (!s.id) {
      p.repeat = f.get("repeat");
      if (p.repeat === "monthly") p.month_rule = f.get("month_rule");
      p.until = p.repeat !== "once" ? f.get("until") || null : null;
    } else {
      Object.assign(p, { id: s.id, key: s.key, scope: s.scope, rev: s.rev });
      if (s.scope === "future") p.until = f.get("until") || null;
    }
    return p;
  }

  scheduleCheck(form) {
    clearTimeout(this.checkTimer);
    this.checkSeq++;
    const out = form.querySelector(".check");
    out.className = "check";
    out.textContent = "";
    this.checkTimer = setTimeout(() => this.liveCheck(form), 450);
  }

  overlapNote(result) {
    const names = result?.shared_rooms;
    return names?.length ? ` Overlap in ${names.join(", ")}.` : "";
  }

  // Controleer overlap tijdens het invullen, zonder op te slaan.
  async liveCheck(form) {
    if (!form.isConnected || this.dlg?.mode !== "booking") return;
    const out = form.querySelector(".check");
    const p = this.bookingPayload(form);
    const seq = ++this.checkSeq;
    if (!Object.keys(p.rooms).length || !p.start || !p.end) {
      out.className = "check";
      out.textContent = "";
      return;
    }
    try {
      const result = await this.mutate(p.id ? "edit" : "create", { ...p, title: p.title || "Controle" }, true);
      if (seq !== this.checkSeq) return;
      const note = this.overlapNote(result);
      out.className = note ? "check info" : "check ok";
      out.textContent = note
        ? note.trim() + " Je kunt opslaan. De vroegst gestarte boeking heeft voorrang. Bij gelijke start geldt de hoogste temperatuur."
        : "Past in de planning.";
    } catch (err) {
      if (seq !== this.checkSeq) return;
      out.className = "check warn";
      out.textContent = message(err);
    }
  }

  async saveBooking(form) {
    const p = this.bookingPayload(form);
    if (!Object.keys(p.rooms).length) return this.alert("Selecteer minimaal één ruimte.", "error");
    let result;
    try {
      result = await this.busy(() => this.mutate(p.id ? "edit" : "create", p));
    } catch (err) {
      if (err?.code !== "stale") throw err;
      await this.refresh();
      const fresh = this.find(p);
      if (!fresh) return this.alert("De boeking is verplaatst of vervallen. Open de planning opnieuw.", "warn");
      const values = Object.entries(fresh.rooms).map(([id, goal]) =>
        `${this.data.rooms[id]?.name} ${degrees(goal)} tot ${this.local(fresh.ends[id]).slice(11)}`);
      this.alert(`${message(err)} Actueel: ${fresh.title} · ${this.whenText(fresh)} · ${values.join(", ")}.`, "warn");
      const reload = document.createElement("button");
      reload.type = "button";
      reload.className = "btn";
      reload.textContent = "Mijn invoer verwerpen en opnieuw laden";
      reload.onclick = () => this.openDialog({ ...this.dlg, rev: fresh.rev });
      this.dialog.querySelector(".dlg-alert").append(" ", reload);
      form.querySelector('[type="submit"]').disabled = true;
      return;
    }
    this.closeDialog();
    const date = p.start.slice(0, 10);
    if (!this.inRange(date)) {
      this.focusDay = date;
      this.followToday = false;
      this.renderToolbar();
      await this.refresh();
    }
    this.toast((p.id ? "Wijziging opgeslagen." : "Boeking opgeslagen.") + this.overlapNote(result));
  }

  roomsView() {
    const entries = Object.entries(this.data.rooms);
    const name = (entity) => this._hass.states[entity]?.attributes?.friendly_name || entity;
    const item = ([id, r]) =>
      html`<li><div class="info"><strong>${r.name}</strong><span class="muted">Basis ${degrees(r.idle)} · voorverwarmen ${r.preheat} min · ${r.climate ? name(r.climate) : "geen thermostaat"}</span></div><div class="row-actions">${
        r.archived
          ? html`<button type="button" class="btn" data-action="room-edit" data-room="${id}">Herstellen</button>`
          : html`<button type="button" class="btn" data-action="room-edit" data-room="${id}">Wijzigen</button><button type="button" class="btn ghost danger" data-action="archive" data-room="${id}">Buiten gebruik</button>`
      }</div></li>`;
    const active = entries.filter(([, r]) => !r.archived);
    const archived = entries.filter(([, r]) => r.archived);
    return this.frame({
      title: "Ruimtes",
      body: html`<p class="hint">${this.data.control ? "Thermostaatbesturing staat aan." : "Simulatie: thermostaten worden niet aangestuurd."} Wijzigen via Instellingen › Apparaten &amp; diensten › Scouting Ruimteplanner › Configureren.</p>
${active.length ? html`<ul class="rooms-list" style="margin-top:12px">${active.map(item)}</ul>` : html`<p>Nog geen ruimtes.</p>`}
${archived.length ? html`<h3 class="section">Buiten gebruik</h3><ul class="rooms-list">${archived.map(item)}</ul>` : ""}`,
      foot: html`<button type="button" class="btn" data-action="close">Sluiten</button><button type="button" class="btn primary" data-action="room-add" autofocus>+ Ruimte toevoegen</button>`,
    });
  }

  roomView(s) {
    const r = s.id ? this.data.rooms[s.id] : { name: "", idle: 14, preheat: 0, climate: "" };
    const { min, max, step } = this.temperatureRange(r.climate);
    const linked = Object.fromEntries(
      Object.entries(this.data.rooms)
        .filter(([id, room]) => id !== s.id && !room.archived && room.climate)
        .map(([, room]) => [room.climate, room.name]),
    );
    const name = (entity) => this._hass.states[entity]?.attributes?.friendly_name || entity;
    const climates = [
      ...new Set([...Object.keys(this._hass.states).filter((k) => k.startsWith("climate.")), ...(r.climate ? [r.climate] : [])]),
    ].sort((a, b) => name(a).localeCompare(name(b), "nl"));
    return this.frame({
      title: !s.id ? "Ruimte toevoegen" : r.archived ? `${r.name} herstellen` : `${r.name} wijzigen`,
      form: 'data-form="room"',
      body: html`<div class="fields">
<label class="field"><span>Naam</span><input name="name" required maxlength="100" value="${r.name}" autofocus></label>
<div class="pair"><label class="field"><span>Basistemperatuur (°C)</span><input type="number" name="idle" min="${min}" max="${max}" step="${step}" required value="${r.idle}"></label>
<label class="field"><span>Voorverwarmen (minuten)</span><input type="number" name="preheat" min="0" max="360" step="5" required value="${r.preheat}"></label></div>
<label class="field"><span>Thermostaat</span><select name="climate"><option value="">Geen thermostaat</option>${climates.map(
        (c) =>
          html`<option value="${c}" ${c === r.climate ? "selected" : ""} ${linked[c] ? "disabled" : ""}>${name(c)}${linked[c] ? ` (gekoppeld aan ${linked[c]})` : ""}</option>`,
      )}</select></label>
${r.climate && this.data.control ? html`<label class="field" hidden><input type="checkbox" name="handover" value="${r.climate}" required disabled> Ik neem de oude thermostaat (${name(r.climate)}) zelf over. De huidige instelling blijft staan.</label>` : ""}
<p class="hint">De basistemperatuur geldt als er geen boeking is. Met voorverwarmen zet de planner de thermostaat zoveel minuten vóór de start alvast op de temperatuur van de boeking.</p>
</div>`,
      foot: html`<button type="button" class="btn" data-action="back">Terug</button><button type="submit" class="btn primary">${r.archived ? "Herstellen" : "Opslaan"}</button>`,
    });
  }

  async saveRoom(form) {
    const f = Object.fromEntries(new FormData(form));
    await this.busy(() =>
      this.mutate("room", {
        id: this.dlg.id || null,
        rev: this.dlg.rev,
        name: f.name,
        idle: Number(f.idle),
        preheat: Number(f.preheat),
        climate: f.climate,
      }),
    );
    this.openDialog({ mode: "rooms" });
    this.alert(`${f.name.trim()} opgeslagen.`);
  }
}

if (!customElements.get(TAG)) customElements.define(TAG, ScoutingPlanner);
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === TAG)) {
  window.customCards.push({
    type: TAG,
    name: "Scouting Ruimteplanner",
    description: "Plan opkomsten en verhuur per ruimte, met dag-, week- en maandweergave.",
    documentationURL: "https://github.com/Timminater/scouting-planner",
  });
}
