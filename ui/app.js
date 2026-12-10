// Черновые экраны. Работают только через API (/api/...), учётной логики здесь нет.
"use strict";

const TYPES = {
  purchase: "Поступление товаров", sale: "Реализация товаров",
  receipt: "Оприходование товаров", issue: "Списание товаров",
};
// В поступлении и реализации контрагент обязателен; в оприходовании и списании его нет.
const COUNTERPARTY_LABEL = { purchase: "Поставщик", sale: "Покупатель" };
const app = document.getElementById("app");
const errorBox = document.getElementById("error");

// ---------- Общие функции ----------

async function api(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = res.status === 204 ? null : await res.json();
  if (!res.ok) {
    let msg = data && data.message;
    if (!msg && data && Array.isArray(data.detail)) {
      msg = "Проверьте поля: " + data.detail.map(d => d.loc.slice(1).join(".")).join(", ");
    }
    const err = new Error(msg || `Ошибка ${res.status}`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function showError(e) { errorBox.textContent = e ? e.message || String(e) : ""; errorBox.hidden = !e; }

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) el.append(c instanceof Node ? c : document.createTextNode(c ?? ""));
  return el;
}

const today = () => new Date().toISOString().slice(0, 10);
const monthStart = () => today().slice(0, 8) + "01";
const fmtDate = d => d.slice(8, 10) + "." + d.slice(5, 7) + "." + d.slice(0, 4);
const fmtQty = q => Number(q).toLocaleString("ru-RU", { maximumFractionDigits: 3 });
const field = (label, input) => h("label", {}, label, input);

async function guarded(fn) {
  showError(null);
  try { await fn(); } catch (e) { showError(e); }
}

// Пометка на удаление: объект остаётся в базе, удаляется отдельно («Удаление помеченных»).
function markButton(collection, item) {
  return h("button", {
    title: item.deletion_mark ? "Снять пометку на удаление" : "Пометить на удаление",
    onclick: () => guarded(async () => {
      await api("POST", `/api/${collection}/${item.id}/mark`, { mark: !item.deletion_mark });
      route();
    }),
  }, item.deletion_mark ? "Снять пометку" : "Пометить на удаление");
}

// Для выбора в документе: без помеченных на удаление, кроме уже выбранного.
const selectable = (items, selectedId) => items.filter(i => !i.deletion_mark || i.id === selectedId);
const markedSuffix = item => item.deletion_mark ? " — помечен на удаление" : "";

// ---------- Справочники ----------

function catalogScreen(kind, title) {
  return async () => {
    const items = await api("GET", `/api/${kind}`);
    const code = h("input", { placeholder: "Код" });
    const name = h("input", { placeholder: "Наименование", size: 40 });
    const add = () => guarded(async () => {
      await api("POST", `/api/${kind}`, { code: code.value, name: name.value });
      route();
    });
    const rows = items.map(it => {
      const c = h("input", { value: it.code });
      const n = h("input", { value: it.name, size: 40 });
      const save = () => guarded(async () => {
        await api("PUT", `/api/${kind}/${it.id}`, { code: c.value, name: n.value });
        route();
      });
      return h("tr", { class: it.deletion_mark ? "marked" : "" }, h("td", {}, c), h("td", {}, n),
        h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton(kind, it)));
    });
    app.replaceChildren(
      h("h1", {}, title),
      h("div", { class: "toolbar" }, code, name, h("button", { class: "primary", onclick: add }, "Добавить")),
      h("table", {}, h("tr", {}, h("th", {}, "Код"), h("th", {}, "Наименование"), h("th", {}, "")), rows),
    );
  };
}

// ---------- Организации ----------

async function organizationsScreen() {
  const items = await api("GET", "/api/organizations");
  const name = h("input", { placeholder: "Наименование", size: 40 });
  const prefix = h("input", { placeholder: "Префикс", size: 5, maxlength: 3 });
  let prefixTouched = false;
  prefix.addEventListener("input", () => { prefixTouched = true; });
  // Программа предлагает префикс по названию; пользователь может его исправить.
  name.addEventListener("change", () => guarded(async () => {
    if (!prefixTouched && name.value.trim()) {
      const s = await api("GET", `/api/organizations/suggest-prefix?name=${encodeURIComponent(name.value)}`);
      if (!prefixTouched) prefix.value = s.prefix; // пока ждали ответ, пользователь мог ввести свой
    }
  }));
  const add = () => guarded(async () => {
    await api("POST", "/api/organizations", { name: name.value, prefix: prefix.value || null });
    route();
  });
  const rows = items.map(o => {
    const n = h("input", { value: o.name, size: 40 });
    const p = h("input", { value: o.prefix, size: 5, maxlength: 3, disabled: o.has_documents,
      title: o.has_documents ? "Есть документы — префикс изменить нельзя" : "" });
    const save = () => guarded(async () => {
      await api("PUT", `/api/organizations/${o.id}`, { name: n.value, prefix: p.value });
      route();
    });
    return h("tr", { class: o.deletion_mark ? "marked" : "" }, h("td", {}, n), h("td", {}, p),
      h("td", { class: "muted" }, o.has_documents ? "есть документы" : "документов нет"),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton("organizations", o)));
  });
  app.replaceChildren(
    h("h1", {}, "Организации"),
    h("p", { class: "muted" }, "Префикс стоит в начале номеров документов организации (например, КЛ-ПР-000015). " +
      "Программа предлагает его по названию; после первого документа изменить префикс нельзя."),
    h("div", { class: "toolbar" }, name, prefix, h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Наименование"), h("th", {}, "Префикс"), h("th", {}, ""), h("th", {}, "")), rows),
  );
}

// ---------- Контрагенты ----------

async function counterpartiesScreen() {
  const [items, countries] = await Promise.all([api("GET", "/api/counterparties"), api("GET", "/api/counterparties/countries")]);
  const countrySelect = (value) => h("select", {},
    countries.map(c => h("option", { value: c.code, selected: c.code === value }, `${c.code} — ${c.name}`)));
  const name = h("input", { placeholder: "Наименование", size: 40 });
  const country = countrySelect("UA");
  const code = h("input", { placeholder: "ЄДРПОУ / РНОКПП", size: 16, maxlength: 24 });
  country.addEventListener("change", () => {
    code.placeholder = country.value === "UA" ? "ЄДРПОУ / РНОКПП" : "Налоговый номер";
  });
  // Возможный дубль: программа спрашивает подтверждение и только тогда сохраняет.
  const withConfirm = async (send) => {
    try { await send(false); }
    catch (e) {
      if (!(e.data && e.data.error === "possible_duplicate")) throw e;
      if (!window.confirm(e.message)) return false;
      await send(true);
    }
    return true;
  };
  const add = () => guarded(async () => {
    if (await withConfirm(confirm => api("POST", "/api/counterparties",
      { name: name.value, country: country.value, code: code.value || null, confirm_duplicate: confirm }))) route();
  });
  const rows = items.map(c => {
    const n = h("input", { value: c.name, size: 40 });
    const ct = countrySelect(c.country);
    const k = h("input", { value: c.code, size: 16, maxlength: 24 });
    const save = () => guarded(async () => {
      if (await withConfirm(confirm => api("PUT", `/api/counterparties/${c.id}`,
        { name: n.value, country: ct.value, code: k.value || null, confirm_duplicate: confirm }))) route();
    });
    return h("tr", { class: c.deletion_mark ? "marked" : "" }, h("td", {}, n), h("td", {}, ct), h("td", {}, k),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton("counterparties", c)));
  });
  app.replaceChildren(
    h("h1", {}, "Контрагенты"),
    h("p", { class: "muted" }, "Поставщики и покупатели. Код обязателен: для Украины — ЄДРПОУ (8 цифр) или РНОКПП (10 цифр), " +
      "проверяется контрольная цифра; для иностранцев — налоговый номер их страны. Если код уже есть у другого контрагента " +
      "или есть похожее название, программа спросит подтверждение."),
    h("div", { class: "toolbar" }, name, country, code, h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Наименование"), h("th", {}, "Страна"), h("th", {}, "Код"), h("th", {}, "")),
      rows.length ? rows : h("tr", {}, h("td", { colspan: 4, class: "muted" }, "Контрагентов нет"))),
  );
}

// ---------- Валюты ----------

const fmtRate = r => Number(r).toLocaleString("ru-RU", { maximumFractionDigits: 6 });

async function currenciesScreen() {
  const items = await api("GET", "/api/currencies");
  const base = items.find(c => c.is_base);
  const code = h("input", { placeholder: "Код (EUR)", size: 8, maxlength: 3 });
  const name = h("input", { placeholder: "Наименование — для известных кодов подставится само", size: 50 });
  const add = () => guarded(async () => {
    await api("POST", "/api/currencies", { code: code.value, name: name.value || null });
    route();
  });
  const rows = items.map(c => {
    const n = h("input", { value: c.name, size: 30 });
    const save = () => guarded(async () => { await api("PUT", `/api/currencies/${c.id}`, { name: n.value }); route(); });
    const rate = c.is_base ? "1 (основная валюта)"
      : c.last_rate ? `${fmtRate(c.last_rate)} ${base.code} за ${c.last_multiplicity} ${c.code} с ${fmtDate(c.last_rate_date)}`
      : "курс не введён";
    return h("tr", { class: c.deletion_mark ? "marked" : "" },
      h("td", {}, c.is_base ? h("strong", {}, c.code) : h("a", { href: `#/currency/${c.id}` }, c.code)),
      h("td", {}, n), h("td", { class: "num" }, c.decimals), h("td", {}, rate),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ",
        c.is_base ? "" : h("button", { onclick: () => location.hash = `#/currency/${c.id}` }, "Курсы"), " ",
        c.is_base ? "" : markButton("currencies", c)));
  });
  app.replaceChildren(
    h("h1", {}, "Валюты"),
    h("p", { class: "muted" }, `Основная валюта учёта — ${base.code} (${base.name}). Она задаётся страной установки; ` +
      "себестоимость и остатки всегда считаются в ней. Курс, введённый на дату, действует до следующей даты с курсом."),
    h("div", { class: "toolbar" }, code, name, h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Код"), h("th", {}, "Наименование"), h("th", { class: "num" }, "Знаков"),
      h("th", {}, "Последний курс"), h("th", {}, "")), rows),
  );
}

async function currencyRatesScreen(id) {
  const [items, rates] = await Promise.all([api("GET", "/api/currencies"), api("GET", `/api/currencies/${id}/rates`)]);
  const c = items.find(x => x.id === id);
  const base = items.find(x => x.is_base);
  const date = h("input", { type: "date", value: today() });
  const rate = h("input", { type: "number", step: "0.000001", min: "0", placeholder: "Курс" });
  const mult = h("input", { type: "number", min: "1", value: 1, size: 5 });
  const add = () => guarded(async () => {
    if (!(Number(rate.value) > 0)) throw new Error("Укажите курс больше нуля");
    await api("POST", `/api/currencies/${id}/rates`, { rate_date: date.value, rate: rate.value, multiplicity: Number(mult.value) });
    route();
  });
  const del = r => () => guarded(async () => { await api("DELETE", `/api/currencies/${id}/rates/${r.rate_date}`); route(); });
  app.replaceChildren(
    h("h1", {}, `Курсы ${c.code} — ${c.name}`),
    h("p", { class: "muted" }, `Сколько ${base.code} стоят указанное количество ${c.code}. ` +
      "Если на дату курс уже есть, он будет исправлен."),
    h("div", { class: "toolbar" }, field("Дата", date), field(`Курс, ${base.code}`, rate), field(`За сколько ${c.code}`, mult),
      h("button", { class: "primary", onclick: add }, "Записать курс"),
      h("button", { onclick: () => location.hash = "#/currencies" }, "Назад")),
    h("table", {}, h("tr", {}, h("th", {}, "Дата"), h("th", { class: "num" }, "Курс"), h("th", { class: "num" }, "Кратность"), h("th", {}, "")),
      rates.length ? rates.map(r => h("tr", {}, h("td", {}, fmtDate(r.rate_date)), h("td", { class: "num" }, fmtRate(r.rate)),
        h("td", { class: "num" }, r.multiplicity), h("td", {}, h("button", { onclick: del(r) }, "Удалить"))))
        : h("tr", {}, h("td", { colspan: 4, class: "muted" }, "Курсов нет"))),
  );
}

// ---------- Список документов ----------

function statusBadge(d) {
  if (d.deletion_mark) return h("span", { class: "badge deleted" }, "помечен на удаление");
  return h("span", { class: d.posted ? "badge" : "badge draft" }, d.posted ? "проведён" : "не проведён");
}

async function documentsScreen(params) {
  const start = h("input", { type: "date", value: params.get("start") || monthStart() });
  const end = h("input", { type: "date", value: params.get("end") || today() });
  const type = h("select", {}, h("option", { value: "" }, "Все"),
    Object.entries(TYPES).map(([k, v]) => h("option", { value: k, selected: params.get("type") === k }, v)));
  const reload = () => { location.hash = `#/documents?start=${start.value}&end=${end.value}&type=${type.value}`; };

  const q = new URLSearchParams({ start: start.value, end: end.value });
  if (type.value) q.set("doc_type", type.value);
  const docs = await api("GET", `/api/documents?${q}`);

  // Для перестановки в дне нужно знать, сколько документов в дне (с учётом всех видов).
  const dayCount = {};
  if (!type.value) docs.forEach(d => { dayCount[d.doc_day] = (dayCount[d.doc_day] || 0) + 1; });

  const action = (fn) => () => guarded(async () => { await fn(); route(); });
  const rows = [];
  let lastDay = null;
  for (const d of docs) {
    if (d.doc_day !== lastDay) {
      rows.push(h("tr", { class: "day" }, h("td", { colspan: 10 }, fmtDate(d.doc_day))));
      lastDay = d.doc_day;
    }
    const moveBtns = type.value ? [] : [
      h("button", { title: "Выше в дне", disabled: d.day_order === 1,
        onclick: action(() => api("POST", `/api/documents/${d.id}/move`, { position: d.day_order - 1 })) }, "↑"),
      h("button", { title: "Ниже в дне", disabled: d.day_order === dayCount[d.doc_day],
        onclick: action(() => api("POST", `/api/documents/${d.id}/move`, { position: d.day_order + 1 })) }, "↓"),
    ];
    rows.push(h("tr", { class: d.deletion_mark ? "draft marked" : d.posted ? "" : "draft" },
      h("td", { class: "num" }, d.day_order),
      h("td", {}, h("a", { href: `#/document/${d.id}` }, `${TYPES[d.doc_type]} ${d.number}`)),
      h("td", {}, d.doc_date.slice(11, 16)),
      h("td", {}, d.organization),
      h("td", {}, d.counterparty || ""),
      h("td", {}, d.warehouse),
      h("td", { class: "num" }, fmtQty(d.quantity)),
      h("td", {}, statusBadge(d)),
      h("td", {}, d.deletion_mark ? "" : d.posted
        ? h("button", { onclick: action(() => api("POST", `/api/documents/${d.id}/unpost`)) }, "Отменить проведение")
        : h("button", { onclick: action(() => api("POST", `/api/documents/${d.id}/post`)) }, "Провести"),
        " ", markButton("documents", d)),
      h("td", {}, moveBtns),
    ));
  }

  app.replaceChildren(
    h("h1", {}, "Документы"),
    h("div", { class: "toolbar" },
      field("С", start), field("По", end), field("Вид", type),
      h("button", { onclick: reload }, "Показать"),
      h("button", { class: "primary", onclick: () => location.hash = "#/document/new/purchase" }, "+ Поступление"),
      h("button", { class: "primary", onclick: () => location.hash = "#/document/new/sale" }, "+ Реализация"),
      h("button", { onclick: () => location.hash = "#/document/new/receipt" }, "+ Оприходование"),
      h("button", { onclick: () => location.hash = "#/document/new/issue" }, "+ Списание"),
    ),
    type.value ? h("p", { class: "muted" }, "Перестановка в дне доступна, когда показаны все виды документов.") : "",
    h("table", {},
      h("tr", {}, h("th", { class: "num" }, "№ в дне"), h("th", {}, "Документ"), h("th", {}, "Время"),
        h("th", {}, "Организация"), h("th", {}, "Контрагент"), h("th", {}, "Склад"), h("th", { class: "num" }, "Количество"), h("th", {}, "Статус"), h("th", {}, ""), h("th", {}, "Порядок")),
      rows.length ? rows : h("tr", {}, h("td", { colspan: 10, class: "muted" }, "Документов нет")),
    ),
  );
}

// ---------- Форма документа ----------

async function documentScreen(id, newType) {
  const [products, warehouses, organizations, counterparties] = await Promise.all(
    [api("GET", "/api/products"), api("GET", "/api/warehouses"), api("GET", "/api/organizations"),
     api("GET", "/api/counterparties")]);
  const doc = id ? await api("GET", `/api/documents/${id}`) : {
    doc_type: newType, number: "", doc_date: today() + "T" + new Date().toTimeString().slice(0, 5),
    warehouse_id: selectable(warehouses)[0] && selectable(warehouses)[0].id, posted: false, lines: [],
    organization_id: selectable(organizations).length === 1 ? selectable(organizations)[0].id : null,
  };

  const number = h("input", { value: doc.number, placeholder: "присвоится при записи", disabled: true });
  const date = h("input", { type: "datetime-local", value: doc.doc_date.slice(0, 16) });
  // Организацию после записи изменить нельзя: от неё зависит номер документа.
  const org = h("select", { disabled: !!id },
    selectable(organizations, doc.organization_id).length === 1 ? "" : h("option", { value: "" }, "— организация —"),
    selectable(organizations, doc.organization_id).map(o => h("option", { value: o.id, selected: o.id === doc.organization_id },
      `${o.name} (${o.prefix})${markedSuffix(o)}`)));
  const cpLabel = COUNTERPARTY_LABEL[doc.doc_type];
  const cp = h("select", {}, h("option", { value: "" }, `— ${cpLabel ? cpLabel.toLowerCase() : ""} —`),
    selectable(counterparties, doc.counterparty_id).map(c => h("option", { value: c.id, selected: c.id === doc.counterparty_id },
      `${c.name} (${c.code})${markedSuffix(c)}`)));
  const wh = h("select", {}, selectable(warehouses, doc.warehouse_id).map(w =>
    h("option", { value: w.id, selected: w.id === doc.warehouse_id }, w.name + markedSuffix(w))));
  const linesBody = h("tbody");

  const addLine = (ln = {}) => {
    const prod = h("select", {}, h("option", { value: "" }, "— товар —"),
      selectable(products, ln.product_id).map(p => h("option", { value: p.id, selected: p.id === ln.product_id },
        `${p.name} (${p.code})${markedSuffix(p)}`)));
    const qty = h("input", { type: "number", step: "0.001", min: "0", value: ln.quantity ? Number(ln.quantity) : "" });
    const tr = h("tr", {}, h("td", { class: "num" }), h("td", {}, prod), h("td", {}, qty),
      h("td", {}, h("button", { onclick: () => { tr.remove(); renumber(); } }, "Удалить")));
    tr.read = () => ({ product_id: Number(prod.value), quantity: qty.value });
    linesBody.append(tr);
    renumber();
  };
  const renumber = () => [...linesBody.children].forEach((tr, i) => { tr.firstChild.textContent = i + 1; });
  doc.lines.forEach(addLine);
  if (!doc.lines.length) addLine();

  const collect = () => {
    const lines = [...linesBody.children].map(tr => tr.read());
    if (lines.some(l => !l.product_id || !(Number(l.quantity) > 0))) {
      throw new Error("В каждой строке выберите товар и укажите количество больше нуля");
    }
    const body = { doc_date: date.value, warehouse_id: Number(wh.value), lines };
    if (cpLabel) {
      if (!cp.value) throw new Error(`Укажите: ${cpLabel.toLowerCase()}`);
      body.counterparty_id = Number(cp.value);
    }
    return body;
  };

  const save = (andPost) => guarded(async () => {
    const body = collect();
    let saved;
    if (id) {
      saved = await api("PUT", `/api/documents/${id}`, body); // проведённый перепроводится сам
      if (andPost && !saved.posted) saved = await api("POST", `/api/documents/${id}/post`);
    } else {
      if (!org.value) throw new Error("Выберите организацию");
      saved = await api("POST", "/api/documents", { ...body, doc_type: doc.doc_type, organization_id: Number(org.value), post: andPost });
    }
    location.hash = `#/document/${saved.id}`;
    if (id) route();
  });
  const unpost = () => guarded(async () => { await api("POST", `/api/documents/${id}/unpost`); route(); });
  const marked = !!doc.deletion_mark;

  app.replaceChildren(
    h("h1", {}, `${TYPES[doc.doc_type]} ${doc.number || "(новый)"} `,
      id ? statusBadge(doc) : ""),
    marked ? h("p", { class: "notice" }, "Документ помечен на удаление: его нельзя изменить или провести. " +
      "Снимите пометку, чтобы работать с ним, или удалите его в разделе «Удаление помеченных».") : "",
    id ? h("p", { class: "muted" }, `№ ${doc.day_order} в дне ${fmtDate(doc.doc_day)}`) : "",
    h("div", { class: "toolbar" }, field("Номер", number), field("Организация", org), field("Дата", date), cpLabel ? field(cpLabel, cp) : "", field("Склад", wh)),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "num" }, "№"), h("th", {}, "Товар"),
      h("th", {}, "Количество"), h("th", {}, ""))), linesBody),
    h("div", { class: "toolbar" },
      h("button", { onclick: () => addLine() }, "+ Строка"),
      h("span", { style: "flex:1" }),
      marked ? markButton("documents", doc)
      : doc.posted
        ? [h("button", { class: "primary", onclick: () => save(false) }, "Записать (перепровести)"),
           h("button", { onclick: unpost }, "Отменить проведение")]
        : [h("button", { onclick: () => save(false) }, "Записать"),
           h("button", { class: "primary", onclick: () => save(true) }, "Записать и провести")],
      id && !marked ? markButton("documents", doc) : "",
      h("button", { onclick: () => history.back() }, "Назад"),
    ),
    !warehouses.length || !products.length || !organizations.length
      ? h("p", { class: "muted" }, "Сначала заполните справочники «Организации», «Склады» и «Товары».") : "",
  );
  if (marked) {  // помеченный документ только для просмотра
    app.querySelectorAll("input, select, button").forEach(el => {
      if (!["Снять пометку", "Назад"].includes(el.textContent)) el.disabled = true;
    });
  }
}

// ---------- Остатки и обороты ----------

async function orgFilter(params) {
  const organizations = await api("GET", "/api/organizations");
  return h("select", {}, h("option", { value: "" }, "Все организации"),
    organizations.map(o => h("option", { value: o.id, selected: params.get("org") === String(o.id) }, o.name)));
}

async function balancesScreen(params) {
  const on = h("input", { type: "date", value: params.get("on") || today() });
  const boundary = h("select", {},
    h("option", { value: "end", selected: params.get("boundary") !== "start" }, "на конец дня"),
    h("option", { value: "start", selected: params.get("boundary") === "start" }, "на начало дня"));
  const org = await orgFilter(params);
  const rows = await api("GET", `/api/stock/balances?on=${on.value}&boundary=${boundary.value}` +
    (org.value ? `&organization_id=${org.value}` : ""));
  const reload = () => { location.hash = `#/balances?on=${on.value}&boundary=${boundary.value}&org=${org.value}`; };
  app.replaceChildren(
    h("h1", {}, "Остатки товаров"),
    h("div", { class: "toolbar" }, field("Дата", on), field("Момент", boundary), field("Организация", org),
      h("button", { onclick: reload }, "Показать")),
    h("table", {}, h("tr", {}, h("th", {}, "Организация"), h("th", {}, "Склад"), h("th", {}, "Товар"), h("th", { class: "num" }, "Остаток")),
      rows.length ? rows.map(r => h("tr", {}, h("td", {}, r.organization), h("td", {}, r.warehouse), h("td", {}, r.product),
        h("td", { class: "num" }, fmtQty(r.balance))))
        : h("tr", {}, h("td", { colspan: 4, class: "muted" }, "Остатков нет"))),
  );
}

async function turnoversScreen(params) {
  const start = h("input", { type: "date", value: params.get("start") || monthStart() });
  const end = h("input", { type: "date", value: params.get("end") || today() });
  const org = await orgFilter(params);
  const rows = await api("GET", `/api/stock/turnovers?start=${start.value}&end=${end.value}` +
    (org.value ? `&organization_id=${org.value}` : ""));
  const reload = () => { location.hash = `#/turnovers?start=${start.value}&end=${end.value}&org=${org.value}`; };
  const n = v => h("td", { class: "num" }, fmtQty(v));
  app.replaceChildren(
    h("h1", {}, "Остатки и обороты"),
    h("div", { class: "toolbar" }, field("С", start), field("По", end), field("Организация", org),
      h("button", { onclick: reload }, "Показать")),
    h("table", {},
      h("tr", {}, h("th", {}, "Организация"), h("th", {}, "Склад"), h("th", {}, "Товар"), h("th", { class: "num" }, "Нач. остаток"),
        h("th", { class: "num" }, "Приход"), h("th", { class: "num" }, "Расход"), h("th", { class: "num" }, "Кон. остаток")),
      rows.length ? rows.map(r => h("tr", {}, h("td", {}, r.organization), h("td", {}, r.warehouse), h("td", {}, r.product),
        n(r.opening), n(r.receipt), n(r.expense), n(r.closing)))
        : h("tr", {}, h("td", { colspan: 7, class: "muted" }, "Движений нет"))),
  );
}

// ---------- Удаление помеченных ----------

async function deletionScreen(result) {
  const marked = await api("GET", "/api/deletion/marked");
  const link = m => m.kind === "document" ? h("a", { href: `#/document/${m.id}` }, m.name) : m.name;
  const remove = () => guarded(async () => {
    if (!window.confirm(`Удалить помеченные объекты (${marked.length})? Удалённое восстановить нельзя.`)) return;
    await deletionScreen(await api("POST", "/api/deletion/delete-marked"));
  });
  app.replaceChildren(
    h("h1", {}, "Удаление помеченных"),
    h("p", { class: "muted" }, "Здесь все объекты, помеченные на удаление. Программа удаляет только то, на что нет ссылок: " +
      "товар, который есть в документах, останется с пометкой, а в отчёте будет сказано, в каких документах он используется. " +
      "Удалённое восстановить нельзя."),
    result ? h("div", { class: "report" },
      h("p", {}, `Удалено: ${result.deleted.length}. Не удалено: ${result.kept.length}.`),
      result.kept.length ? h("table", {}, h("tr", {}, h("th", {}, "Вид"), h("th", {}, "Не удалено"), h("th", {}, "Причина")),
        result.kept.map(k => h("tr", {}, h("td", {}, k.title), h("td", {}, k.name), h("td", {}, k.reason)))) : "") : "",
    h("table", {}, h("tr", {}, h("th", {}, "Вид"), h("th", {}, "Наименование")),
      marked.length ? marked.map(m => h("tr", {}, h("td", {}, m.title), h("td", {}, link(m))))
        : h("tr", {}, h("td", { colspan: 2, class: "muted" }, "Помеченных объектов нет"))),
    h("div", { class: "toolbar" },
      h("button", { class: "primary", disabled: !marked.length, onclick: remove }, "Удалить помеченные")),
  );
}

// ---------- Маршруты ----------

async function route() {
  const [path, query] = (location.hash.slice(1) || "/documents").split("?");
  const params = new URLSearchParams(query || "");
  const parts = path.split("/").filter(Boolean);
  document.querySelectorAll("nav a").forEach(a =>
    a.classList.toggle("active", a.getAttribute("href").slice(2) === parts[0] ||
      (parts[0] === "document" && a.getAttribute("href") === "#/documents") ||
      (parts[0] === "currency" && a.getAttribute("href") === "#/currencies")));
  showError(null);
  try {
    if (parts[0] === "organizations") await organizationsScreen();
    else if (parts[0] === "counterparties") await counterpartiesScreen();
    else if (parts[0] === "products") await catalogScreen("products", "Товары")();
    else if (parts[0] === "warehouses") await catalogScreen("warehouses", "Склады")();
    else if (parts[0] === "balances") await balancesScreen(params);
    else if (parts[0] === "turnovers") await turnoversScreen(params);
    else if (parts[0] === "deletion") await deletionScreen();
    else if (parts[0] === "currencies") await currenciesScreen();
    else if (parts[0] === "currency") await currencyRatesScreen(Number(parts[1]));
    else if (parts[0] === "document" && parts[1] === "new") await documentScreen(null, parts[2]);
    else if (parts[0] === "document") await documentScreen(Number(parts[1]));
    else await documentsScreen(params);
  } catch (e) { showError(e); }
}

window.addEventListener("hashchange", route);
route();
