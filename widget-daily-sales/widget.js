// Ventas del día: el total de hoy en pesos; toca un monto por cada venta. El motivo: la cinta de una caja, 7 días de barras con hoy en dorado y la meta diaria como línea punteada.
const AMOUNTS = [50, 100, 500];   // montos rápidos, MXN
const MAIN = 100;
const META = 1000;                // meta diaria, MXN
const LOCALE = "es-MX";

const DAY = 86400000;
const dayAt = (year, month, day) => Date.UTC(year, month - 1, day) / DAY;
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const dayOf = (when, zone) => {
  if (typeof when === "string" && /^\d{4}-\d{2}-\d{2}([T ][\d:.]+)?$/.test(when)) return dayAt(+when.slice(0, 4), +when.slice(5, 7), +when.slice(8, 10));
  if (typeof when === "number" && Math.abs(when) < 1e7) return when;
  const date = new Date(typeof when === "number" && when >= 1e9 && when < 4e9 ? when * 1000 : when ?? NaN), p = {};
  if (isNaN(date)) return NaN;
  for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(date)) p[type] = +value;
  return dayAt(p.year, p.month, p.day);
};
const sayDay = (day, locale, options = { weekday: "short", month: "short", day: "numeric" }) => formatOf(locale, { ...options, timeZone: "UTC" }).format(new Date(day * DAY));
const count = (n, one, many = one + "s") => n + " " + (+n === 1 ? one : many);
const daysFrom = (first, n) => Array.from({ length: n }, (_, i) => first + i);
const midnights = (now, n = 3) => Array.from({ length: n }, (_, i) => { const d = new Date(now); return { at: new Date(d.getFullYear(), d.getMonth(), d.getDate() + i + 1).getTime() + 1000, state: {} }; });

const FULL = { maxWidth: "infinity", maxHeight: "infinity" };
const system = ({ ground = { light: "#FFFFFF", dark: "#1F1F1F" }, well = { light: "#F4F4F4", dark: "#2C2C2C" }, ink = { light: "#1A1A1A", dark: "#EFEFEF" }, gray = { light: "#1A1A1AB3", dark: "#EFEFEFB3" }, accent = ink, muted = { light: "#1A1A1A9E", dark: "#EFEFEF8C" } } = {}) => {
  const t = (s, font, weight, o = {}) => Text(String(s), { font, weight, color: ink, lineLimit: 1, ...o }), pill = (label, color, { icon, font = 15, ...o }) => HStack({ spacing: 6, clip: "capsule", ...o }, icon ? Icon(icon, { font: 17, weight: "semibold", color }) : null, t(label, font, "semibold", { color, padding: { trailing: icon ? 4 : 0 } }));
  return { ground, well, ink, gray, accent, muted, t, second: (s, font = 15, o = {}) => t(s, font, "regular", { color: gray, ...o }),
    main: (label, action, args, o = {}) => Button({ action, args }, pill(label, ground, { height: 40, padding: { horizontal: 16 }, background: ink, ...o })),
    quiet: (label, action, args, o = {}) => Button({ action, args }, pill(label, ink, { height: 32, padding: { horizontal: 12 }, border: { color: { color: ink, opacity: 0.2 }, width: 1 }, ...o })),
    hero: (label, value, font = 34, o = {}) => VStack({ align: "leading", spacing: 2 }, t(label, 15, "regular", { color: gray }), t(value, font, "bold", { contentTransition: "numericText", accentable: true, ...o })),
    root: { containerBackground: { linear: [ground, ground] }, tint: accent, color: ink, lineGap: 3, padding: 4, ...FULL } }; };

const S = system({ ground: { light: "#045A7E", dark: "#003A54" }, well: { light: "#014867", dark: "#012A3E" }, ink: { light: "#FFFFFF", dark: "#FFFFFF" }, gray: { light: "#FFFFFFC7", dark: "#FFFFFFB8" }, accent: { light: "#FED48C", dark: "#FED48C" }, muted: { light: "#FFFFFFBF", dark: "#FFFFFF9E" } });
const { t, second, hero, root, ink: INK, gray: GRAY, accent: GOLD } = S;
const FAINT = { color: "#FFFFFF", opacity: 0.18 };
const LEFT = { maxWidth: "infinity", frameAlign: "leading" };

// Pesos, a lo más 4 dígitos: $950, $9,850, $12.5K, $1.2M
const trim = x => String(x >= 100 ? Math.round(x) : Math.round(x * 10) / 10);
const money = v => { const a = Math.round(v || 0); return a >= 1e6 ? "$" + trim(a / 1e6) + "M" : a >= 1e4 ? "$" + trim(a / 1e3) + "K" : "$" + new Intl.NumberFormat(LOCALE).format(a); };

const todayOf = ctx => dayOf(ctx.now, ctx.timeZone);
const entry = (ctx, d) => ctx.state.log[d] ?? { t: 0, n: 0, u: [] };
const totalOn = (ctx, d) => entry(ctx, d).t;
const canUndo = ctx => (entry(ctx, todayOf(ctx)).u || []).length > 0;

function stats(ctx) {
  const today = todayOf(ctx), week = daysFrom(today - 6, 7).map(d => totalOn(ctx, d));
  const month = daysFrom(today - 29, 30).map(d => totalOn(ctx, d));
  return { week, sum: week.reduce((a, b) => a + b, 0), hits: week.filter(v => v >= META).length, month, monthSum: month.reduce((a, b) => a + b, 0), yesterday: totalOn(ctx, today - 1) };
}

const heroOf = (ctx, font = 34) => { const e = entry(ctx, todayOf(ctx)); return hero(e.n ? count(e.n, "venta") + " hoy" : "Ventas de hoy", money(e.t), font, { privacy: true, minScale: 0.7, ...LEFT }); };
// Lo que falta para la meta del día; la versión larga también dice de cuánto es la meta.
const goalText = (ctx, long) => { const v = entry(ctx, todayOf(ctx)).t;
  if (v >= META) return long ? "Meta de " + money(META) + " cumplida" + (v > META ? ", +" + money(v - META) : "") : "Meta cumplida";
  return long ? "Meta " + money(META) + " · faltan " + money(META - v) : "Meta: faltan " + money(META - v); };
const goalBar = (ctx, w, h = 6) => { const share = Math.min(1, entry(ctx, todayOf(ctx)).t / META);
  return ZStack({ align: "leading", width: w, height: h, privacy: true, label: "Meta diaria, " + Math.round(share * 100) + "%" },
    Capsule({ fill: FAINT, width: w, height: h }),
    Capsule({ fill: GOLD, accentable: true, width: Math.max(h, share * w), height: h, hidden: share === 0 })); };

const undoBtn = ctx => Button({ action: "undo", hidden: !canUndo(ctx) }, Icon("arrow-bend-up-left", { label: "Deshacer última venta", font: 17, weight: "semibold", color: INK, width: 40, height: 40, border: { color: { color: "#FFFFFF", opacity: 0.4 }, width: 1 }, clip: "circle" }));
const addBtn = (amount, main) => main ? S.main("+$" + amount, "add", { amount }, { maxWidth: "infinity" }) : S.quiet("+$" + amount, "add", { amount }, { height: 40 });
const keys = (ctx, all) => HStack({ spacing: 8, margin: { horizontal: -4, bottom: -4 } }, (all ? AMOUNTS : [MAIN]).map(a => addBtn(a, a === MAIN)), undoBtn(ctx));

// La semana: una barra por día, hoy en dorado, y la meta como línea punteada. Un día sin ventas es un punto en la base.
function week(ctx, w, h, barW) {
  const today = todayOf(ctx), days = daysFrom(today - 6, 7), vals = days.map(d => totalOn(ctx, d)), max = Math.max(...vals, META);
  const goalY = Math.round(h - META / max * h);
  const bars = HStack({ spacing: 0, width: w }, days.map((d, i) => {
    const v = vals[i], now = d === today;
    return [i ? Spacer({ minLength: 0 }) : null, VStack({ spacing: 6, width: Math.min(barW + 8, Math.floor(w / 7)) },
      ZStack({ align: "bottom", width: barW, height: h, privacy: true, label: sayDay(d, LOCALE, { weekday: "long" }) + ", " + money(v) },
        Capsule({ fill: v > 0 || now ? (now ? GOLD : GRAY) : FAINT, accentable: now, width: barW, height: Math.max(barW, v / max * h) })),
      t(sayDay(d, LOCALE, { weekday: "narrow" }), 13, now ? "semibold" : "regular", { color: now ? INK : GRAY }))];
  }));
  return ZStack({ align: "topLeading", width: w }, bars,
    Path({ d: [["M", 0, 0.5], ["L", 1, 0.5]], stroke: { color: "#FFFFFF", opacity: 0.6 }, lineWidth: 1.5, dash: [4, 4], width: w, height: 2, offset: { y: goalY - 1 }, label: "Meta diaria " + money(META) }));
}

const stat = (label, value) => VStack({ align: "leading", spacing: 4, maxWidth: "infinity", frameAlign: "leading" }, second(label, 13), t(value, 15, "semibold", { privacy: true }));
const statRow = (ctx, s) => HStack({ spacing: 8, align: "top" }, stat("Ayer", money(s.yesterday)), stat("Prom. diario", money(s.sum / 7)), stat("En meta", s.hits + " de 7 días"));
const head = (label, value) => HStack({ spacing: 8 }, t(label, 17, "semibold", LEFT), value ? t(value, 17, "semibold", { privacy: true }) : null);
// 30 días: un punto lleno de dorado es un día que llegó a la meta.
const month = (ctx, s, w, cols = 10) => { const pad = (cols - 30 % cols) % cols, rows = (30 + pad) / cols;
  return Dots({ data: [...Array(pad).fill(null), ...s.month.map(v => v > 0 ? 0.25 + 0.75 * Math.min(1, v / META) : 0)], columns: cols, gap: 0.3, shape: "rounded", color: GOLD, empty: FAINT, today: 29 + pad, width: w, height: w / cols * rows, privacy: true, label: "Últimos 30 días, " + money(s.monthSum) }); };

widget = {
  layout: 2,
  initialState: { log: {} },
  refreshMinutes: 720,
  timeline(ctx) { return midnights(ctx.now); },
  actions: {
    add(ctx, args) {
      const d = todayOf(ctx), e = entry(ctx, d), a = Number(args?.amount) || MAIN;
      ctx.state.log[d] = { t: e.t + a, n: e.n + 1, u: [...(e.u || []), a].slice(-30) };
      for (const k of Object.keys(ctx.state.log)) if (+k < d - 60) delete ctx.state.log[k];
    },
    undo(ctx) {
      const d = todayOf(ctx), e = entry(ctx, d), u = [...(e.u || [])];
      if (!u.length) return;
      const a = u.pop();
      ctx.state.log[d] = { t: Math.max(0, e.t - a), n: Math.max(0, e.n - 1), u };
    },
  },
  render(ctx) {
    const f = ctx.family, gap = Spacer({ minLength: 8 }), W = ctx.width - 40;
    if (f === "small") return VStack({ ...root, align: "leading", spacing: 0 }, heroOf(ctx), Spacer({ minLength: 8, maxHeight: 8 }), goalBar(ctx, W), gap, keys(ctx, false));
    if (f === "medium") return HStack({ ...root, align: "top", spacing: 16 },
      VStack({ align: "leading", spacing: 0, width: 153, maxHeight: "infinity" }, heroOf(ctx, 28), Spacer({ minLength: 4, maxHeight: 4 }), second(goalText(ctx, false), 15, { minScale: 0.85, privacy: true }), gap, keys(ctx, false)),
      Object.values(ctx.state.log).some(e => e.t > 0) ? week(ctx, 133, 98, 12)
        : Icon("coins", { font: 72, style: "duotone", color: INK, fill: GOLD, label: "Sin ventas aún", width: 133, maxHeight: "infinity" }));
    const s = stats(ctx);
    if (f === "extraWide") { const col = Math.floor((ctx.width - 72) / 2);
      return HStack({ ...root, align: "top", spacing: 32 },
        VStack({ align: "leading", spacing: 0, ...FULL }, heroOf(ctx), Spacer({ minLength: 6, maxHeight: 6 }), second(goalText(ctx, true), 15, { privacy: true, minScale: 0.85 }), Spacer({ minLength: 8, maxHeight: 8 }), goalBar(ctx, col), Spacer({ minLength: 16 }),
          head("Esta semana", money(s.sum)), Spacer({ minLength: 8, maxHeight: 8 }), week(ctx, col, 56, 22), Spacer({ minLength: 16 }), keys(ctx, true)),
        VStack({ align: "leading", spacing: 0, ...FULL }, head("Últimos 30 días", money(s.monthSum)), Spacer({ minLength: 8, maxHeight: 8 }), month(ctx, s, col - 35, 7), Spacer({ minLength: 16 }), statRow(ctx, s))); }
    const big = f === "extraLarge";
    return VStack({ ...root, align: "leading", spacing: 0 },
      heroOf(ctx), Spacer({ minLength: 6, maxHeight: 6 }), second(goalText(ctx, true), 15, { privacy: true, minScale: 0.85 }), Spacer({ minLength: 8, maxHeight: 8 }), goalBar(ctx, W), Spacer({ minLength: 16 }),
      head("Esta semana", money(s.sum)), Spacer({ minLength: 8, maxHeight: 8 }), week(ctx, W, big ? 96 : 56, 24), Spacer({ minLength: 16 }),
      statRow(ctx, s), Spacer({ minLength: 16 }),
      big ? [head("Últimos 30 días", money(s.monthSum)), Spacer({ minLength: 8, maxHeight: 8 }), month(ctx, s, W), Spacer({ minLength: 16 })] : null,
      keys(ctx, true));
  },
  extraWide: ctx => widget.render(ctx),
  lockScreen: {
    circular: ctx => { const v = entry(ctx, todayOf(ctx)).t; return Gauge({ value: Math.min(v, META), min: 0, max: META, label: "Ventas", valueLabel: money(v), style: "circularCapacity", privacy: true }); },
    rectangular: ctx => { const e = entry(ctx, todayOf(ctx)); return VStack({ align: "leading", spacing: 0, maxWidth: "infinity", frameAlign: "leading" },
      Text("Ventas de hoy", { font: 15, weight: "semibold", lineLimit: 1 }),
      Text(money(e.t) + " · " + count(e.n, "venta"), { font: 15, lineLimit: 1, minScale: 0.6, privacy: true }),
      Progress({ value: Math.min(e.t, META), total: META, privacy: true })); },
    inline: ctx => Text("Ventas hoy " + money(entry(ctx, todayOf(ctx)).t), { lineLimit: 1, privacy: true }),
  },
  control: ctx => ({ title: "Venta de $100", value: money(entry(ctx, todayOf(ctx)).t) + " hoy", icon: "coins", action: "add", args: { amount: MAIN }, privacy: true }),
};
