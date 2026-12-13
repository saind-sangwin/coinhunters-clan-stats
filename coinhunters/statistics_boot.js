"use strict";
let busy = false;
function frame(title, note = "") {
  $("title").textContent = title;
  $("notice").textContent = note;
  view.replaceChildren();
}
async function load(body) {
  if (busy) return;
  busy = view.inert = tabs.inert = true;
  $("notice").textContent = "Загружаем статистику…";
  try {
    const response = await fetch("/api", {
      method: "POST",
      cache: "no-store",
      redirect: "error",
      headers: {
        "Content-Type": "application/json",
        Authorization: tg.initData,
      },
      body: JSON.stringify(body),
    });
    if (response.status === 401) {
      frame("Статистика клана", "Сессия истекла. Откройте приложение заново.");
      tabs.hidden = true;
      return;
    }
    if (!response.ok) throw new Error();
    const data = await response.json();
    renderStatisticsApp(data);
  } catch {
    frame("Статистика клана", "Не удалось загрузить данные.");
    view.append(button("Повторить", () => load(body)));
  } finally {
    busy = view.inert = tabs.inert = false;
  }
}
function renderStatisticsApp(v) {
  tabs.replaceChildren();
  tabs.hidden = true;
  if (v.screen === "distribution") clanBreakdown(v);
  else clanStatistics(v);
  tabs.hidden = false;
  for (const [label, route] of [
    ["Статистика", "reports"],
    ["Доли HUNT", "huntplan"],
  ]) {
    const tab = button(label, () => load({ route, days: statsDays }));
    tab.setAttribute(
      "aria-current",
      String((route === "reports") === (v.screen === "statistics")),
    );
    tabs.append(tab);
  }
  window.scrollTo(0, 0);
}
$("close").onclick = () => tg?.close();
tg?.ready();
tg?.expand();
if (tg?.initData) load({ route: "reports", days: 7 });
else frame("Статистика клана", "Откройте приложение в Telegram.");
