"use strict";
const tg = window.Telegram?.WebApp,
  $ = (id) => document.getElementById(id);
const view = $("view"),
  tabs = $("nav");

function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function button(label, fn, cls) {
  const node = element("button", label, cls);
  node.type = "button";
  node.onclick = fn;
  return node;
}
function disclosure(label, content, open = false) {
  const d = element("details", null, "read-detail");
  d.open = open;
  d.append(element("summary", label), content);
  return d;
}
function clanBreakdown(v) {
  const report = v.breakdown;
  frame("Доли HUNT", report.clan);
  if (report.message) {
    view.append(element("p", report.message));
    return;
  }
  const box = element("section", null, "stat-panel");
  box.append(
    element("h2", report.name),
    element(
      "p",
      statNumber(report.points) +
        " очк. · " +
        statNumber(report.total) +
        " HUNT",
    ),
  );
  for (const row of report.rows) {
    const line = element("div", null, "stat-topline");
    line.append(
      element("strong", row.name),
      element("b", statNumber(row.amount) + " HUNT"),
    );
    const track = element("div", null, "stat-track"),
      bar = element("i");
    bar.style.width = (100 * row.amount) / report.total + "%";
    track.append(bar);
    box.append(
      line,
      track,
      element("p", statNumber(row.points) + " очк.", "meta"),
    );
  }
  view.append(box);
}
const statMetrics = {
  missions: ["Вклад в миссии", "очк."],
  damage: ["Урон в осадах", "урона"],
  coins: ["В казну", "монет"],
  hunt: ["Получено HUNT", "HUNT"],
  mission_coins: ["Монеты в миссиях", "монет"],
  items: ["Предметы в миссиях", "шт."],
  hits: ["Удары в осадах", "уд."],
  sieges: ["Участия в осадах", "уч."],
  xp: ["Опыт", "XP"],
  internal_xp: ["XP от раздач", "XP"],
};
let statsMetric = "missions",
  statsDays = 7;
const statNumber = (n) =>
  new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 }).format(n);
const statShort = (n) =>
  Math.abs(n) < 10000
    ? statNumber(n)
    : new Intl.NumberFormat("ru-RU", {
        notation: "compact",
        maximumFractionDigits: 1,
      }).format(n);
function statDate(at, opts) {
  return new Date(at * 1000).toLocaleString("ru-RU", {
    timeZone: "UTC",
    ...opts,
  });
}
function statSeries(v, key) {
  const source = new Map(v.series.map((p) => [p.at, p.values[key] || 0]));
  if (!source.size) return [];
  const hourly = v.days === 1,
    step = hourly ? 3600 : 86400;
  const start = v.days
    ? Math.floor((v.stats.now - v.days * 86400) / step) * step
    : Math.min(...source.keys());
  const health = v.stats.statuses.find(
    (s) =>
      s[0] ===
      (["damage", "hits", "sieges"].includes(key) ? "sieges" : "ledger"),
  );
  const points = [];
  for (let at = start; at <= v.stats.now; ) {
    points.push({
      at,
      value: source.get(at) || 0,
      uncovered: Boolean(
        v.days &&
          health?.[1] &&
          at + step <= health[1] &&
          !v.series.some((p) => p.at === at && key in p.values),
      ),
    });
    if (v.days) at += step;
    else {
      const next = new Date(at * 1000);
      next.setUTCMonth(next.getUTCMonth() + 1);
      at = next.getTime() / 1000;
    }
  }
  return points;
}
function trendChart(v, key) {
  const points = statSeries(v, key),
    box = element("section", null, "stat-panel");
  box.append(
    element("h2", "Динамика"),
    element(
      "div",
      statMetrics[key][0] +
        " · " +
        (v.days === 1 ? "по часам" : v.days ? "по дням" : "по месяцам") +
        " · UTC",
      "meta",
    ),
  );
  if (!points.some((p) => p.value)) {
    box.append(element("p", "За этот период нет записанных значений.", "meta"));
    return box;
  }
  const chart = element("div", null, "stat-plot"),
    bars = element("div", null, "stat-bars");
  const range = element("input");
  range.type = "range";
  range.min = 0;
  range.max = points.length - 1;
  range.step = 1;
  range.setAttribute("aria-label", "Интервал графика");
  const label = element("output", null, "stat-tip"),
    axis = element("div", null, "stat-axis");
  const date = (at) =>
    statDate(
      at,
      v.days === 1
        ? { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }
        : v.days
          ? { day: "numeric", month: "short" }
          : { month: "short", year: "numeric" },
    );
  const max = Math.max(...points.map((p) => p.value), 0),
    min = Math.min(...points.map((p) => p.value), 0),
    span = max - min;
  for (const p of points) {
    const col = element(
        "div",
        null,
        p.uncovered ? "stat-col missing" : "stat-col",
      ),
      bar = element("i");
    bar.style.bottom = (100 * (Math.min(0, p.value) - min)) / span + "%";
    bar.style.height = (100 * Math.abs(p.value)) / span + "%";
    if (p.value < 0) bar.className = "negative";
    col.append(bar);
    bars.append(col);
  }
  const chosen = (i) => {
    const p = points[i];
    range.value = i;
    label.textContent =
      date(p.at) +
      " · " +
      (p.uncovered
        ? "до начала наблюдений"
        : statNumber(p.value) + " " + statMetrics[key][1]);
    range.setAttribute("aria-valuetext", label.textContent);
    Array.from(bars.children).forEach((n, j) =>
      n.classList.toggle("on", i === j),
    );
  };
  range.oninput = () => chosen(Number(range.value));
  chosen(points.map((p) => p.value !== 0).lastIndexOf(true));
  chart.append(bars, range);
  axis.append(
    element("span", date(points[0].at)),
    element("span", date(points.at(-1).at)),
  );
  box.append(chart, axis, label);
  if (points.some((p) => p.uncovered))
    box.append(element("div", "Штриховка — до начала наблюдений.", "meta"));
  return box;
}
function memberStats(row, days) {
  const dialog = element("dialog", null, "stat-dialog"),
    close = button("Закрыть", () => dialog.close());
  dialog.setAttribute("aria-label", "Карточка участника");
  dialog.append(
    element("h2", row.name),
    element(
      "p",
      days ? "Последние " + days + " дн." : "Вся собранная история",
      "meta",
    ),
  );
  const grid = element("div", null, "stat-kpis");
  for (const [key, [name, unit]] of Object.entries(statMetrics)) {
    const cell = element("div", null, "stat-kpi");
    cell.append(
      element("small", name),
      element("strong", statNumber(row[key] || 0)),
      element("small", unit),
    );
    grid.append(cell);
  }
  dialog.append(grid, close);
  document.body.append(dialog);
  dialog.onclose = () => dialog.remove();
  dialog.showModal();
}
function clanStatistics(v) {
  statsDays = v.days;
  frame("Статистика клана");
  {
    $("title").textContent = v.stats?.clan || "Статистика клана";
    if (v.mission) {
      const m = v.mission,
        card = element("section", null, "stat-panel");
      card.append(
        element("h2", m.name),
        element(
          "p",
          (m.complete ? "Выполнено · " : "") +
            statNumber(m.points) +
            " из " +
            statNumber(m.goal) +
            " очк.",
        ),
      );
      const track = element("div", null, "stat-track"),
        bar = element("i");
      bar.style.width = Math.min(100, (100 * m.points) / m.goal) + "%";
      track.append(bar);
      card.append(track);
      view.append(card);
    }
  }
  const periods = element("div", null, "stat-periods");
  for (const [n, label] of [
    [1, "24 ч"],
    [7, "7 дн."],
    [30, "30 дн."],
    [90, "90 дн."],
    [0, "Всё время"],
  ]) {
    const b = button(label, () => load({ route: "reports", days: n }));
    b.setAttribute("aria-pressed", String(n === v.days));
    periods.append(b);
  }
  view.append(periods);
  const data = v.stats,
    rows = data.rows;
  const totals = Object.fromEntries(
    Object.keys(statMetrics).map((k) => [
      k,
      rows.reduce((sum, r) => sum + (r[k] || 0), 0),
    ]),
  );
  const kpis = element("div", null, "stat-kpis"),
    focus = element("div");
  if (v.member) {
    const personal = button(
      "",
      () => memberStats(v.member, v.days),
      "personal-stats",
    );
    personal.append(
      element("span", "Мой вклад"),
      element("strong", v.member.name + "  ›"),
    );
    view.append(personal);
  }
  view.append(kpis, focus);
  function select(key) {
    statsMetric = key;
    kpis.replaceChildren();
    focus.replaceChildren();
    for (const k of ["missions", "damage", "coins", "hunt"]) {
      const b = button("", () => select(k), "stat-kpi");
      b.setAttribute("aria-pressed", String(k === key));
      b.append(
        element("small", statMetrics[k][0]),
        element("strong", statShort(totals[k])),
      );
      kpis.append(b);
    }
    const picker = element("select");
    picker.setAttribute("aria-label", "Показатель статистики");
    for (const [k, [name]] of Object.entries(statMetrics)) {
      const option = element("option", name);
      option.value = k;
      picker.append(option);
    }
    picker.value = key;
    picker.onchange = () => select(picker.value);
    focus.append(picker, trendChart(v, key));
    const ranked = rows
        .slice()
        .sort((a, b) => b[key] - a[key] || a.name.localeCompare(b.name, "ru")),
      leader = element("section", null, "stat-panel");
    leader.append(
      element("h2", "Вклад участников"),
      element(
        "div",
        statMetrics[key][0] +
          " · всего " +
          statNumber(totals[key]) +
          " " +
          statMetrics[key][1],
        "meta",
      ),
    );
    const search = element("input");
    search.type = "search";
    search.placeholder = "Найти участника";
    search.setAttribute("aria-label", "Поиск по участникам");
    const content = element("div"),
      max = Math.max(1, ...ranked.map((r) => Math.abs(r[key] || 0)));
    let limit = 5;
    function draw() {
      content.replaceChildren();
      const found = ranked.filter((r) =>
        r.name
          .toLocaleLowerCase()
          .includes(search.value.trim().toLocaleLowerCase()),
      );
      for (const r of found.slice(0, limit)) {
        const b = button("", () => memberStats(r, v.days), "stat-rank"),
          line = element("div"),
          track = element("div", null, "stat-track"),
          bar = element("i");
        line.append(
          element("span", r.name),
          element("strong", statNumber(r[key] || 0)),
        );
        bar.style.width = (100 * Math.abs(r[key] || 0)) / max + "%";
        track.append(bar);
        b.append(line, track);
        content.append(b);
      }
      if (!found.length)
        content.append(element("p", "Нет участников по этому запросу."));
      if (found.length > limit)
        content.append(
          button("Показать ещё · " + (found.length - limit), () => {
            limit += 10;
            draw();
          }),
        );
    }
    search.oninput = () => {
      limit = 5;
      draw();
    };
    leader.append(search, content);
    draw();
    focus.append(leader);
  }
  select(statsMetric);
  const sources = element("div"),
    names = {
      roster: "Состав",
      ledger: "Журнал",
      mission: "Миссии",
      sieges: "Осады",
    };
  sources.append(
    element(
      "p",
      "Нулевое значение означает отсутствие записанного события. Урон и удары отнесены к дате окончания осады.",
    ),
  );
  for (const [source, first, last, error, gaps] of data.statuses) {
    sources.append(
      element(
        "p",
        (names[source] || source) +
          " · " +
          (last
            ? statDate(last, {
                day: "numeric",
                month: "short",
                hour: "2-digit",
                minute: "2-digit",
              }) + " UTC"
            : "нет обновлений") +
          (gaps ? " · возможные пропуски: " + gaps : "") +
          (error ? " · ошибка сбора" : ""),
      ),
    );
  }
  if (data.error || data.unresolved || data.statuses.some((s) => s[3] || s[4]))
    view.append(
      element(
        "p",
        "Данные могут быть неполными. Подробности — в источниках.",
        "meta",
      ),
    );
  if (data.unresolved)
    sources.append(
      element("p", "Событий без однозначного участника: " + data.unresolved),
    );
  view.append(disclosure("Источники и полнота данных", sources));
}
