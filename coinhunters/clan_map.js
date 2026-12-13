"use strict";
window.ClanWorld = (() => {
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  function btn(cls, text, fn, label = text) {
    const b = el("button", cls, text);
    b.type = "button";
    b.onclick = fn;
    b.setAttribute("aria-label", label);
    return b;
  }
  function launcher() {
    const card = btn("cw-launch", "", open, "Открыть карту клана");
    const text = el("span");
    text.append(
      el("strong", "", "Карта клана"),
      el("small", "", "Игроки, добыча и убежища"),
    );
    card.append(text, el("b", "", "›"));
    return card;
  }
  const rarity = {
    common: "Обычный",
    uncommon: "Необычный",
    rare: "Редкий",
    epic: "Эпический",
    legendary: "Легендарный",
    mythic: "Мифический",
  };
  const clock = (stamp) =>
    new Date(stamp * 1000).toLocaleTimeString("ru-RU", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  const positionInterval = 60_000;
  function open() {
    if (document.querySelector("dialog.cw-map")) return;
    mount();
  }
  // A host can provide its own layer and local points alongside the clan data.
  function mount(host, extra = {}) {
    const saved = extra.state || {};
    const modal = host || el("dialog", "cw-map"),
      head = el("div", "cw-head"),
      name = el("h2", "", "Карта клана");
    const close = btn("cw-round", "×", () => modal.close(), "Закрыть карту");
    const modes = el("div", "cw-modes"),
      bar = el("div", "cw-bar"),
      info = el("span", "", "Загрузка…");
    const stage = el("div", "cw-stage"),
      viewport = el("div", "cw-scroll"),
      world = el("div", "cw-world"),
      picture = el("img", "cw-island");
    const list = el("section", "cw-list"),
      zoom = el("div", "cw-zoom"),
      status = el("div", "cw-status");
    const controller = new AbortController(),
      signal = controller.signal;
    const app = window.Telegram?.WebApp;
    const players = btn("", "Игроки", () => change(false)),
      flats = btn("", "Убежища", () => change(true));
    const toggle = btn(
      "cw-round",
      "☷",
      () => {
        listing = !listing;
        draw();
      },
      "Список локаций",
    );
    const refresh = btn(
      "cw-refresh",
      "↻",
      () => update(true),
      "Обновить карту",
    );
    const filter = el("input", "cw-search");
    filter.type = "search";
    filter.placeholder = "Локация или игрок";
    filter.setAttribute("aria-label", filter.placeholder);
    const results = el("div");
    filter.oninput = drawList;
    const pins = new Map(),
      cache = new Map();
    let nextPositions = saved.nextPositions || 0, timer;
    if (nextPositions <= performance.now()) {
      saved.data = saved.homes = null;
    }
    let local = !!host && (!saved.layer || saved.layer === "local");
    const localTab = host && btn("", extra.title, () => change(false, false, true));
    let homeRequest = 0,
      data = saved.data,
      homes = saved.homes,
      homeMode = false,
      listing = false,
      loading = false,
      busyHomes = false,
      scale = 1,
      selected = null,
      serial = 0;
    const sheet = el("dialog", "cw-sheet");
    const sheetTitle = el("h2"),
      body = el("div", "cw-detail"),
      sheetHead = el("div", "cw-head");
    sheetHead.append(
      sheetTitle,
      btn("cw-round", "×", () => sheet.close(), "Закрыть локацию"),
    );
    sheet.append(sheetHead, body);
    sheet.onclose = () => {
      selected = null;
      serial++;
    };
    modal.setAttribute("aria-label", "Карта клана");
    sheet.setAttribute("aria-label", "Локация");
    picture.src = "/map-image";
    picture.alt = "Карта CoinHunters";
    picture.draggable = false;
    picture.onerror = () => {
      if (extra.onMapError) return extra.onMapError();
      listing = true;
      draw();
      status.textContent = "Карта не загрузилась. Доступен список локаций.";
    };
    head.append(close, name, toggle);
    if (host) modes.append(localTab);
    modes.append(players, flats);
    bar.append(info, refresh);
    world.append(picture);
    for (const id of ["bridge", "highway"]) {
      const cell = el("img", "cw-cell cw-" + id);
      cell.src = "/art/locations/" + id + ".png";
      cell.alt = "";
      cell.draggable = false;
      cell.onerror = () => (cell.hidden = true);
      world.append(cell);
    }
    viewport.append(world);
    stage.append(viewport, zoom);
    list.append(filter, results);
    list.hidden = true;
    status.setAttribute("role", "status");
    const oldOverflow = document.documentElement.style.overflow;
    let expanded = false;
    if (host) {
      const expand = btn("cw-round", "⛶", () => {
        expanded = !expanded;
        modal.classList.toggle("cw-expanded", expanded);
        document.documentElement.style.overflow = expanded ? "hidden" : oldOverflow;
        expand.textContent = expanded ? "×" : "⛶";
        expand.setAttribute("aria-label", expanded ? "Свернуть карту" : "Развернуть карту");
      }, "Развернуть карту");
      bar.append(toggle, expand);
      document.body.append(sheet);
    } else {
      modal.append(head);
      document.body.append(modal, sheet);
      document.documentElement.style.overflow = "hidden";
      modal.showModal();
    }
    modal.append(modes, bar, stage, list, status);
    const zOut = btn("cw-round", "−", () => resize(scale - 0.5), "Уменьшить");
    const zIn = btn("cw-round", "+", () => resize(scale + 0.5), "Увеличить");
    const zFit = btn("cw-round", host ? "1×" : "⛶", () => resize(1, {x:0.5,y:0.5}), "Вся карта");
    zoom.append(zIn, zOut, zFit);
    function resize(value, center) {
      const sw = viewport.clientWidth,
        sh = viewport.clientHeight;
      if (!sw || !sh) return;
      const x = center?.x ??
        (viewport.scrollLeft + sw / 2 - world.offsetLeft) / world.clientWidth;
      const y = center?.y ??
        (viewport.scrollTop + sh / 2 - world.offsetTop) / world.clientHeight;
      scale = Math.min(3.5, Math.max(1, value));
      world.style.width =
        Math.min(sw, Math.max(extra.minimumWidth ?? 224, ((sh - 24) * 950) / 1642)) * scale + "px";
      viewport.scrollLeft =
        (Number.isFinite(x) ? x : 0.5) * world.clientWidth +
        world.offsetLeft -
        sw / 2;
      viewport.scrollTop =
        (Number.isFinite(y) ? y : 0.5) * world.clientHeight +
        world.offsetTop -
        sh / 2;
      saved.scale = scale;
      extra.paint?.(world, world.clientWidth);
      zOut.disabled = scale <= 1;
      zIn.disabled = scale >= 3.5;
    }
    const observer = new ResizeObserver(() => resize(scale, saved.center));
    observer.observe(viewport);
    extra.controls?.(zoom, resize, viewport, world);
    if (host) {
      viewport.onscroll = () => {
        if (!world.clientWidth || !world.clientHeight) return;
        saved.center = {
          x:(viewport.scrollLeft + viewport.clientWidth/2 - world.offsetLeft)/world.clientWidth,
          y:(viewport.scrollTop + viewport.clientHeight/2 - world.offsetTop)/world.clientHeight,
        };
      };
    }
    let drag;
    viewport.onpointerdown = (e) => {
      if (e.pointerType !== "mouse" || e.button !== 0) return;
      drag = [e.clientX, e.clientY, viewport.scrollLeft, viewport.scrollTop];
    };
    viewport.onpointermove = (e) => {
      if (!drag || !e.buttons) return;
      const dx = e.clientX - drag[0],
        dy = e.clientY - drag[1];
      if (Math.abs(dx) + Math.abs(dy) > 5) {
        viewport.setPointerCapture(e.pointerId);
        viewport.scrollTo(drag[2] - dx, drag[3] - dy);
      }
    };
    viewport.onpointerup = viewport.onpointercancel = () => {
      drag = null;
    };
    async function api(layer, region) {
      const r = await fetch("/api", {
        method: "POST",
        cache: "no-store",
        redirect: "error",
        signal,
        headers: {
          "Content-Type": "application/json",
          Authorization: app.initData,
        },
        body: JSON.stringify({ ...extra.context, route: "world", layer, region }),
      });
      if (!r.ok) {
        if (signal.aborted) throw new Error("Closed");
        if (r.status === 401 || r.status === 403) {
          data = homes = saved.data = saved.homes = null;
          nextPositions = saved.nextPositions = 0;
          if (host) local = true;
          sheet.close();
          results.replaceChildren();
          for (const pin of pins.values()) pin.remove();
          pins.clear();
          homeMode = false;
          cache.clear();
          name.textContent = "Карта клана";
          info.textContent = "Сессия недоступна";
          if (host) draw();
        }
        throw new Error(String(r.status));
      }
      return r.json();
    }
    const entries = (p) =>
      homeMode
        ? homes?.homes[p.id] || []
        : p.people.map((player) => [player, 1]);
    const count = (p) => entries(p).reduce((s, row) => s + row[1], 0);
    function drawList() {
      const source = local ? extra.points : data?.points;
      if (!listing || !source) return;
      const term = filter.value.trim().toLocaleLowerCase("ru");
      results.replaceChildren();
      for (const p of [...source].sort(
        (a, b) => count(b) - count(a) || a.label.localeCompare(b.label, "ru"),
      )) {
        if (
          ![p.label, ...entries(p).map((row) => row[0])].some((s) =>
            s.toLocaleLowerCase("ru").includes(term),
          )
        )
          continue;
        const b = btn("cw-row", p.label, () => inspect(p.id));
        if (!local) b.append(el("strong", "", String(count(p))));
        results.append(b);
      }
      if (!results.childElementCount)
        results.append(el("p", "", "Ничего не найдено"));
      if (!local && data.unplaced.length && !homeMode)
        results.append(el("p", "", "Вне карты · " + data.unplaced.join(", ")));
    }
    function draw() {
      if (host) {
        localTab.setAttribute("aria-pressed", String(local));
        modal.classList.toggle("cw-local", local);
        saved.layer = local ? "local" : homeMode ? "homes" : "people";
        refresh.hidden = local;
        if (local) clearTimeout(timer);
        filter.placeholder = local ? "Найти локацию" : "Локация или игрок";
        filter.setAttribute("aria-label", filter.placeholder);
      }
      players.setAttribute("aria-pressed", String(!homeMode && !local));
      flats.setAttribute("aria-pressed", String(homeMode));
      modal.classList.toggle("cw-homes", homeMode);
      toggle.textContent = listing ? "◫" : "☷";
      toggle.setAttribute(
        "aria-label",
        listing ? "Показать карту" : "Список локаций",
      );
      stage.hidden = listing;
      list.hidden = !listing;
      const source = local ? extra.points : data?.points;
      if (!source) {
        info.textContent = "Загрузка…";
        return;
      }
      if (!local) name.textContent = data.clan;
      const total = source.reduce((s, p) => s + count(p), 0);
      info.textContent = local ? extra.hint :
        (homeMode
          ? "Убежищ · " + homes.total
          : "На карте · " +
            total +
            (data.unplaced.length
              ? " из " + (total + data.unplaced.length)
              : "")) +
        "   /   " +
        clock(homeMode ? homes.at : data.at);
      const ids = new Set(source.map(p => p.id));
      for (const [id, pin] of pins) {
        if (!ids.has(id)) {
          pin.remove();
          pins.delete(id);
        }
      }
      for (const p of source) {
        const n = count(p);
        let pin = pins.get(p.id);
        if (!pin) {
          pin = btn("cw-point", "", () => inspect(p.id), p.label);
          pin.dataset.point = p.id;
          pins.set(p.id, pin);
          world.append(pin);
        }
        pin.title = p.label;
        pin.style.left = p.x + "%";
        pin.style.top = p.y + "%";
        pin.setAttribute("aria-label", local ? p.label : p.label + " · " + n);
        extra.decorate?.(pin, p);
        if (pin.dataset.count !== String(n)) {
          pin.dataset.count = n;
          pin.replaceChildren();
          if (n) pin.append(el("span", "cw-flag", n));
        }
        if (local) extra.mark?.(pin, p);
      }
      drawList();
    }
    function showPeople(p) {
      const people = entries(p),
        total = count(p);
      const card = el("section", "cw-group");
      card.append(
        el("h3", "", (homeMode ? "Убежища" : "Здесь сейчас") + " · " + total),
      );
      for (const [who, n] of people) {
        const line = el("div", "cw-row");
        line.append(el("span", "", who));
        if (homeMode) line.append(el("strong", "", n + " кв."));
        card.append(line);
      }
      if (!total)
        card.append(
          el(
            "p",
            "",
            homeMode
              ? "У клана здесь нет квартир."
              : "Здесь пока никого из клана.",
          ),
        );
      return card;
    }
    async function inspect(id) {
      if (local) return extra.select(id);
      if (!data) return;
      const p = data.points.find((item) => item.id === id);
      const current = ++serial;
      selected = id;
      sheetTitle.textContent = p.label;
      body.replaceChildren(showPeople(p));
      if (extra.footer) {
        if (sheet.lastElementChild !== body) sheet.lastElementChild.remove();
        const footer = extra.footer(id, () => sheet.close());
        if (footer) sheet.append(footer);
      }
      body.scrollTop = 0;
      if (!sheet.open) sheet.showModal();
      if (homeMode) return;
      const loot = el("section", "cw-group"),
        rows = el("div", "", "Загружаем…");
      loot.append(el("h3", "", "Добыча и шанс"), rows);
      body.append(loot);
      try {
        const cached = cache.get(id);
        const result =
          cached?.expires > Date.now() ? cached.result : await api("loot", id);
        if (current !== serial || signal.aborted) return;
        if (result.region !== id) throw new Error();
        if (result !== cached?.result)
          cache.set(id, { result, expires: Date.now() + 600000 });
        rows.replaceChildren();
        if (!result.items.length)
          rows.append(
            el(
              "p",
              "",
              result.special
                ? "Для форта нет таблицы добычи."
                : "Обычная добыча не указана.",
            ),
          );
        for (const item of result.items) {
          const row = el("div", "cw-row cw-loot"),
            img = el("img"),
            label = el("span", "", item.name);
          img.alt = "";
          img.dataset.rarity = item.rarity;
          img.onerror = () => (img.hidden = true);
          if (item.image) img.src = item.image;
          else img.hidden = true;
          if (rarity[item.rarity])
            label.append(el("small", "", rarity[item.rarity]));
          row.append(
            img,
            label,
            el("strong", "", String(item.chance).replace(".", ",") + "%"),
          );
          rows.append(row);
        }
      } catch {
        if (current === serial)
          rows.replaceChildren(
            btn("cw-row", "Загрузить добычу ещё раз", () => inspect(id)),
          );
      }
    }
    async function change(value, force = false, useLocal = false) {
      if (value && busyHomes) return;
      if (!useLocal && !data) {
        if (!host) return;
        const attempt = ++homeRequest;
        status.textContent = "Загружаем данные клана…";
        await update(false, true);
        if (signal.aborted || attempt !== homeRequest || !data) return;
      }
      const request = ++homeRequest;
      if (!value) {
        busyHomes = false;
        flats.textContent = "Убежища";
      }
      if (value && (!homes || force || Date.now() / 1000 - homes.at > 300)) {
        busyHomes = true;
        flats.textContent = "Убежища…";
        status.textContent = "Собираем данные о квартирах…";
        try {
          let result;
          do {
            result = await api("homes");
            if (request !== homeRequest || signal.aborted) return;
            if (result.homes && (!homeMode || result.at !== homes?.at)) {
              local = false;
              homes = saved.homes = result;
              homeMode = true;
              draw();
              if (selected && sheet.open) {
                const point = data.points.find((item) => item.id === selected);
                if (point) body.replaceChildren(showPeople(point));
              }
            }
            if (result.pending)
              await new Promise((resolve) => setTimeout(resolve, 2000));
          } while (
            result.pending &&
            request === homeRequest &&
            !signal.aborted
          );
          if (request !== homeRequest || signal.aborted) return;
          if (result.stale || !result.homes) throw new Error();
        } catch {
          if (request === homeRequest)
            status.textContent = homes
              ? "Показана последняя полная сводка. Обновить удалось не всех."
              : "Данные о квартирах неполные. Повторите через минуту.";
          return;
        } finally {
          if (request === homeRequest) {
            flats.textContent = "Убежища";
            busyHomes = false;
          }
        }
      }
      local = useLocal;
      homeMode = value;
      status.textContent = "";
      filter.value = "";
      draw();
      if (!local) {
        if (value) schedule();
        else update();
      }
    }
    function schedule(delay = positionInterval) {
      clearTimeout(timer);
      if (!signal.aborted) timer = setTimeout(() => update(), delay);
    }
    let pending;
    function update(manual = false, initial = false) {
      if (signal.aborted || (local && !initial)) return;
      if (loading) return pending;
      pending = refreshData(manual);
      return pending;
    }
    async function refreshData(manual) {
      schedule();
      if (document.hidden || busyHomes) return;
      if (homeMode) {
        if (manual || Date.now() / 1000 - homes.at > 300)
          await change(true, true);
        return;
      }
      const remaining = nextPositions - performance.now();
      if (remaining > 0) {
        if (manual || !data) status.textContent = "Позиции обновляются раз в минуту.";
        schedule(remaining);
        return;
      }
      nextPositions = performance.now() + positionInterval;
      loading = true;
      refresh.disabled = true;
      try {
        const next = await api("people");
        if (signal.aborted) return;
        if (data && data.clan !== next.clan) {
          homeRequest++;
          busyHomes = false;
          flats.textContent = "Убежища";
          homes = saved.homes = null;
          cache.clear();
          sheet.close();
          homeMode = false;
        }
        saved.nextPositions = nextPositions;
        data = saved.data = next;
        status.textContent = "";
        draw();
        if (sheet.open && selected && !homeMode) {
          const p = data.points.find((item) => item.id === selected);
          if (p) body.firstElementChild.replaceWith(showPeople(p));
        }
      } catch (err) {
        if (!data && !local) info.textContent = "Карта недоступна";
        status.textContent =
          err.message === "401"
            ? "Откройте приложение заново."
            : err.message === "403"
              ? "Не удалось подтвердить участие в клане."
              : "Не удалось обновить данные. Повторим через минуту.";
      } finally {
        loading = false;
        refresh.disabled = false;
        if (!local) schedule();
      }
    }
    document.addEventListener("visibilitychange", () => update(), { signal });
    function dispose() {
      clearTimeout(timer);
      controller.abort();
      observer.disconnect();
      detach?.disconnect();
      sheet.close();
      sheet.remove();
      if (!host) modal.remove();
      if (!host || expanded) document.documentElement.style.overflow = oldOverflow;
    }
    const detach = host && new MutationObserver(() => {
      if (!host.isConnected) dispose();
    });
    if (host) detach.observe(host.parentNode, { childList: true });
    else modal.onclose = dispose;
    extra.onReady?.({draw, resize, viewport, world, showLocal: () => change(false, false, true)});
    const initialLayer = saved.layer;
    draw();
    resize(saved.scale || 1, saved.center || {x:0.5, y:0});
    if (initialLayer === "homes") change(true);
    else if (!local) update();
  }
  return { open, launcher, mount };
})();
