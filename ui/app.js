// Черновые экраны. Работают только через API (/api/...), учётной логики здесь нет.
"use strict";

const TYPES = {
  purchase: "Поступление товаров", sale: "Реализация товаров",
  receipt: "Оприходование товаров", issue: "Списание товаров", revaluation: "Переоценка товаров",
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
  // 202 — изменение отправлено владельцу на подтверждение: сообщаем, это не ошибка.
  if (res.status === 202 && data && data.pending) { flash = data.message; showInfo(flash); }
  if (!res.ok) {
    let msg = data && data.message;
    if (!msg && data && Array.isArray(data.detail)) {
      msg = "Проверьте поля: " + data.detail.map(d => d.loc.slice(1).join(".")).join(", ");
    }
    // Сеанс закончился или нужно сменить пароль — показываем экран входа поверх текущего.
    if (res.status === 401 && data && data.error === "not_logged_in" && !url.startsWith("/api/auth/")) {
      setTimeout(startApp); throw new Error("Войдите в программу");
    }
    if (res.status === 403 && data && data.error === "must_change_password") {
      setTimeout(startApp); throw new Error(msg);
    }
    const err = new Error(msg || `Ошибка ${res.status}`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function showError(e) { errorBox.classList.remove("info"); errorBox.textContent = e ? e.message || String(e) : ""; errorBox.hidden = !e; }
let flash = null;  // сообщение, которое нужно показать после перерисовки экрана
function showInfo(msg) { errorBox.textContent = msg; errorBox.classList.add("info"); errorBox.hidden = !msg; }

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
const fmtMoney = m => m == null ? "—" : Number(m).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fmtQty = q => Number(q).toLocaleString("ru-RU", { maximumFractionDigits: 3 });
const field = (label, input) => h("label", {}, label, input);

// Права вошедшего пользователя (сервер всё равно проверяет каждое действие; экран только прячет лишнее).
const can = right => !!(currentUser && currentUser.rights.includes(right));
const PRICED = ["purchase", "sale", "receipt", "revaluation"];
const canEditDoc = t => can(`${t}.edit`) && (!PRICED.includes(t) || can("special.see_sums"));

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
    // У товара — ставка НДС по умолчанию, у склада — вид цен, по которым он продаёт.
    const isProduct = kind === "products";
    const field_ = isProduct ? "vat_rate_id" : "price_kind_id";
    const [items, refs] = await Promise.all([api("GET", `/api/${kind}`),
      api("GET", isProduct ? "/api/vat-rates" : "/api/price-kinds")]);
    const def = refs.find(r => r.is_default);
    const refTitle = isProduct ? "Ставка НДС" : "Вид цен продажи";
    const rateSelect = (value) => h("select", {}, h("option", { value: "" }, `по умолчанию (${def ? def.name : "—"})`),
      selectable(refs, value).map(r => h("option", { value: r.id, selected: r.id === value }, r.name + markedSuffix(r))));
    const extra = sel => ({ [field_]: sel.value ? Number(sel.value) : null });
    const withVat = true;
    const code = h("input", { placeholder: "Код" });
    const name = h("input", { placeholder: "Наименование", size: 40 });
    const rate = rateSelect(null);
    const add = () => guarded(async () => {
      await api("POST", `/api/${kind}`, { code: code.value, name: name.value, ...extra(rate) });
      route();
    });
    const rows = items.map(it => {
      const c = h("input", { value: it.code });
      const n = h("input", { value: it.name, size: 40 });
      const r = rateSelect(it[field_]);
      const save = () => guarded(async () => {
        await api("PUT", `/api/${kind}/${it.id}`, { code: c.value, name: n.value, ...extra(r) });
        route();
      });
      return h("tr", { class: it.deletion_mark ? "marked" : "" }, h("td", {}, c), h("td", {}, n),
        withVat ? h("td", {}, r) : "",
        h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton(kind, it)));
    });
    app.replaceChildren(
      h("h1", {}, title),
      h("div", { class: "toolbar" }, code, name, withVat ? field(refTitle, rate) : "",
        h("button", { class: "primary", onclick: add }, "Добавить")),
      h("table", {}, h("tr", {}, h("th", {}, "Код"), h("th", {}, "Наименование"),
        withVat ? h("th", {}, refTitle) : "", h("th", {}, "")), rows),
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
    const payer = h("input", { type: "checkbox", checked: o.vat_payer });
    const method = h("select", { disabled: o.has_documents,
      title: o.has_documents ? "Есть документы — метод изменить нельзя" : "" },
      Object.entries(COST_METHODS).map(([k, v]) => h("option", { value: k, selected: k === o.cost_method }, v)));
    const save = () => guarded(async () => {
      await api("PUT", `/api/organizations/${o.id}`, { name: n.value, prefix: p.value, vat_payer: payer.checked,
        ...(o.has_documents ? {} : { cost_method: method.value }) });
      route();
    });
    // Дата запрета изменения: ставит и снимает тот, у кого есть право «Изменение в закрытом периоде».
    const closedEdit = can("special.closed_period") && can("organizations.edit");
    const closed = h("input", { type: "date", value: o.closed_until || "", disabled: !closedEdit });
    const setClosed = () => guarded(async () => {
      await api("PUT", `/api/organizations/${o.id}/closed-until`, { closed_until: closed.value || null }); route();
    });
    return h("tr", { class: o.deletion_mark ? "marked" : "" }, h("td", {}, n), h("td", {}, p),
      h("td", {}, h("label", { class: "inline" }, payer, "плательщик НДС")), h("td", {}, method),
      h("td", {}, closed, closedEdit ? h("button", { onclick: setClosed, title: "Пустая дата — снять запрет" }, "Установить") : ""),
      h("td", { class: "muted" }, o.has_documents ? "есть документы" : "документов нет"),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton("organizations", o)));
  });
  app.replaceChildren(
    h("h1", {}, "Организации"),
    h("p", { class: "muted" }, "Префикс стоит в начале номеров документов организации (например, КЛ-ПН-2026-000015). " +
      "Программа предлагает его по названию; после первого документа изменить префикс нельзя."),
    h("div", { class: "toolbar" }, name, prefix, h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Наименование"), h("th", {}, "Префикс"), h("th", {}, "НДС"), h("th", {}, "Себестоимость"), h("th", { title: "Документы по эту дату включительно меняются только с правом «Изменение в закрытом периоде»" }, "Дата запрета изменения"), h("th", {}, ""), h("th", {}, "")), rows),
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
    const incl = h("input", { type: "checkbox", checked: c.prices_include_vat });
    const save = () => guarded(async () => {
      if (await withConfirm(confirm => api("PUT", `/api/counterparties/${c.id}`,
        { name: n.value, country: ct.value, code: k.value || null, confirm_duplicate: confirm,
          prices_include_vat: incl.checked }))) route();
    });
    return h("tr", { class: c.deletion_mark ? "marked" : "" }, h("td", {}, n), h("td", {}, ct), h("td", {}, k),
      h("td", {}, h("label", { class: "inline" }, incl, "цены с НДС")),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", markButton("counterparties", c)));
  });
  app.replaceChildren(
    h("h1", {}, "Контрагенты"),
    h("p", { class: "muted" }, "Поставщики и покупатели. Код обязателен: для Украины — ЄДРПОУ (8 цифр) или РНОКПП (10 цифр), " +
      "проверяется контрольная цифра; для иностранцев — налоговый номер их страны. Если код уже есть у другого контрагента " +
      "или есть похожее название, программа спросит подтверждение."),
    h("div", { class: "toolbar" }, name, country, code, h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Наименование"), h("th", {}, "Страна"), h("th", {}, "Код"), h("th", {}, "Цены в документах"), h("th", {}, "")),
      rows.length ? rows : h("tr", {}, h("td", { colspan: 5, class: "muted" }, "Контрагентов нет"))),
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

// ---------- Цены ----------

async function pricesScreen(params) {
  const kinds = await api("GET", "/api/price-kinds");
  const name = h("input", { placeholder: "Новый вид цен, например «Розничная»", size: 34 });
  const inclNew = h("input", { type: "checkbox", checked: true });
  const addKind = () => guarded(async () => {
    await api("POST", "/api/price-kinds", { name: name.value, includes_vat: inclNew.checked }); route();
  });
  const kindRows = kinds.map(k => {
    const n = h("input", { value: k.name, size: 24 });
    const incl = h("input", { type: "checkbox", checked: k.includes_vat });
    const save = () => guarded(async () => {
      await api("PUT", `/api/price-kinds/${k.id}`, { name: n.value, includes_vat: incl.checked }); route();
    });
    const makeDefault = () => guarded(async () => { await api("POST", `/api/price-kinds/${k.id}/default`); route(); });
    return h("tr", { class: k.deletion_mark ? "marked" : "" }, h("td", {}, n),
      h("td", {}, h("label", { class: "inline" }, incl, "цены с НДС")),
      h("td", {}, k.is_default ? h("strong", {}, "по умолчанию") : h("button", { onclick: makeDefault }, "Сделать по умолчанию")),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", k.is_default ? "" : markButton("price-kinds", k)));
  });
  const active = selectable(kinds);
  const kindId = Number(params.get("kind")) || (active[0] && active[0].id);
  const kindSel = h("select", {}, active.map(k => h("option", { value: k.id, selected: k.id === kindId }, k.name)));
  const on = h("input", { type: "date", value: params.get("on") || today() });
  const reload = () => { location.hash = `#/prices?kind=${kindSel.value}&on=${on.value}`; };
  kindSel.addEventListener("change", reload);
  on.addEventListener("change", reload);
  let table = h("p", { class: "muted" }, "Добавьте вид цен, чтобы вводить цены.");
  if (kindId) {
    const [products, current] = await Promise.all([api("GET", "/api/products"),
      api("GET", `/api/prices?price_kind_id=${kindId}&on=${on.value}`)]);
    const byProduct = Object.fromEntries(current.map(r => [r.product_id, r]));
    const inputs = [];
    const rows = selectable(products).map(p => {
      const cur = byProduct[p.id];
      const inp = h("input", { type: "number", step: "0.01", min: "0", size: 10, placeholder: "новая цена" });
      inputs.push([p, inp]);
      return h("tr", {}, h("td", {}, `${p.name} (${p.code})`),
        h("td", { class: "num" }, cur ? fmtMoney(cur.price) : h("span", { class: "muted" }, "нет цены")),
        h("td", {}, cur ? fmtDate(cur.price_date) : ""), h("td", {}, inp));
    });
    const saveAll = () => guarded(async () => {
      const changed = inputs.filter(([, inp]) => inp.value !== "");
      if (!changed.length) throw new Error("Введите новые цены в последнем столбце");
      for (const [p, inp] of changed) {
        await api("POST", "/api/prices", { price_kind_id: kindId, product_id: p.id, price_date: on.value, price: inp.value });
      }
      route();
    });
    table = [
      h("table", {}, h("tr", {}, h("th", {}, "Товар"), h("th", { class: "num" }, "Цена на дату"), h("th", {}, "Действует с"),
        h("th", {}, `Новая цена с ${fmtDate(on.value)}`)), rows),
      h("div", { class: "toolbar" }, h("button", { class: "primary", onclick: saveAll }, `Записать новые цены с ${fmtDate(on.value)}`)),
    ];
  }
  app.replaceChildren(
    h("h1", {}, "Цены"),
    h("p", { class: "muted" }, "Вид цен — набор цен на товары по датам («Розничная», «Оптовая», цены отдельного магазина). " +
      "Цена действует с указанной даты до следующей. У склада (магазина) можно указать вид цен, по которым он продаёт; " +
      "из него цена подставляется в реализацию."),
    h("table", {}, h("tr", {}, h("th", {}, "Вид цен"), h("th", {}, ""), h("th", {}, ""), h("th", {}, "")), kindRows),
    h("div", { class: "toolbar" }, name, h("label", { class: "inline" }, inclNew, "цены с НДС"),
      h("button", { onclick: addKind }, "Добавить вид цен")),
    h("h2", {}, "Цены товаров"),
    h("div", { class: "toolbar" }, field("Вид цен", kindSel), field("На дату", on)),
    h("div", {}, table),
  );
}

// ---------- Ставки НДС ----------

const COST_METHODS = { average: "Средневзвешенная", fifo: "ФИФО", retail: "По цене продажи" };
const VAT_KINDS = { rate: "Процент", exempt: "Не облагается", not_payer: "Без НДС (не плательщик)" };

async function vatRatesScreen() {
  const items = await api("GET", "/api/vat-rates");
  const name = h("input", { placeholder: "Наименование", size: 16 });
  const kind = h("select", {}, Object.entries(VAT_KINDS).map(([k, v]) => h("option", { value: k }, v)));
  const percent = h("input", { type: "number", step: "0.01", min: "0", placeholder: "%", size: 6 });
  const from = h("input", { type: "date" });
  const to = h("input", { type: "date" });
  kind.addEventListener("change", () => { percent.disabled = kind.value !== "rate"; if (percent.disabled) percent.value = ""; });
  const add = () => guarded(async () => {
    await api("POST", "/api/vat-rates", { name: name.value, kind: kind.value, percent: percent.value || null,
      active_from: from.value || null, active_to: to.value || null });
    route();
  });
  const rows = items.map(r => {
    const n = h("input", { value: r.name, size: 16 });
    const f = h("input", { type: "date", value: r.active_from || "" });
    const t = h("input", { type: "date", value: r.active_to || "" });
    const save = () => guarded(async () => {
      await api("PUT", `/api/vat-rates/${r.id}`, { name: n.value, active_from: f.value || null, active_to: t.value || null });
      route();
    });
    const makeDefault = () => guarded(async () => { await api("POST", `/api/vat-rates/${r.id}/default`); route(); });
    return h("tr", { class: r.deletion_mark ? "marked" : "" }, h("td", {}, n), h("td", {}, VAT_KINDS[r.kind]),
      h("td", { class: "num" }, r.percent == null ? "" : `${Number(r.percent)}%`), h("td", {}, f), h("td", {}, t),
      h("td", {}, r.is_default ? h("strong", {}, "по умолчанию") : h("button", { onclick: makeDefault }, "Сделать по умолчанию")),
      h("td", {}, h("button", { onclick: save }, "Сохранить"), " ", r.is_default ? "" : markButton("vat-rates", r)));
  });
  app.replaceChildren(
    h("h1", {}, "Ставки НДС"),
    h("p", { class: "muted" }, "Ставка по умолчанию подставляется в документ, если у товара не указана своя ставка. " +
      "Процент ставки после создания не меняется: если закон изменил ставку, укажите старой дату окончания и добавьте новую."),
    h("div", { class: "toolbar" }, field("Наименование", name), field("Вид", kind), field("Процент", percent),
      field("Действует с", from), field("по", to), h("button", { class: "primary", onclick: add }, "Добавить")),
    h("table", {}, h("tr", {}, h("th", {}, "Наименование"), h("th", {}, "Вид"), h("th", { class: "num" }, "Процент"),
      h("th", {}, "Действует с"), h("th", {}, "по"), h("th", {}, ""), h("th", {}, "")), rows),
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
    Object.entries(TYPES).filter(([k]) => can(`${k}.view`)).map(([k, v]) => h("option", { value: k, selected: params.get("type") === k }, v)));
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
      rows.push(h("tr", { class: "day" }, h("td", { colspan: 11 }, fmtDate(d.doc_day))));
      lastDay = d.doc_day;
    }
    // Перестановка — когда видны все виды документов дня (иначе номера в дне не сойдутся) и есть право проводить.
    const restricted = currentUser.organizations.length || currentUser.warehouses.length;
    const moveBtns = type.value || restricted || !Object.keys(TYPES).every(t => can(`${t}.view`)) || !can(`${d.doc_type}.post`) ? [] : [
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
      h("td", { class: "num" }, d.amount === null ? "" : `${fmtMoney(d.amount)} ${d.currency}`),
      h("td", {}, statusBadge(d)),
      h("td", {}, d.deletion_mark ? "" : d.posted
        ? (can(`${d.doc_type}.post`) ? h("button", { onclick: action(() => api("POST", `/api/documents/${d.id}/unpost`)) }, "Отменить проведение") : "")
        : (can(`${d.doc_type}.post`) && canEditDoc(d.doc_type) ? h("button", { onclick: action(() => api("POST", `/api/documents/${d.id}/post`)) }, "Провести") : ""),
        " ", can(`${d.doc_type}.mark`) ? markButton("documents", d) : ""),
      h("td", {}, moveBtns),
    ));
  }

  app.replaceChildren(
    h("h1", {}, "Документы"),
    h("div", { class: "toolbar" },
      field("С", start), field("По", end), field("Вид", type),
      h("button", { onclick: reload }, "Показать"),
      canEditDoc("purchase") ? h("button", { class: "primary", onclick: () => location.hash = "#/document/new/purchase" }, "+ Поступление") : "",
      canEditDoc("sale") ? h("button", { class: "primary", onclick: () => location.hash = "#/document/new/sale" }, "+ Реализация") : "",
      canEditDoc("receipt") ? h("button", { onclick: () => location.hash = "#/document/new/receipt" }, "+ Оприходование") : "",
      canEditDoc("issue") ? h("button", { onclick: () => location.hash = "#/document/new/issue" }, "+ Списание") : "",
      canEditDoc("revaluation") ? h("button", { onclick: () => location.hash = "#/document/new/revaluation" }, "+ Переоценка") : "",
    ),
    type.value ? h("p", { class: "muted" }, "Перестановка в дне доступна, когда показаны все виды документов.") : "",
    h("table", {},
      h("tr", {}, h("th", { class: "num" }, "№ в дне"), h("th", {}, "Документ"), h("th", {}, "Время"),
        h("th", {}, "Организация"), h("th", {}, "Контрагент"), h("th", {}, "Склад"), h("th", { class: "num" }, "Количество"), h("th", { class: "num" }, "Сумма"), h("th", {}, "Статус"), h("th", {}, ""), h("th", {}, "Порядок")),
      rows.length ? rows : h("tr", {}, h("td", { colspan: 11, class: "muted" }, "Документов нет")),
    ),
  );
}

// ---------- Форма документа ----------

const WITH_PRICES = ["purchase", "sale", "receipt", "revaluation"];  // в списании цен нет: себестоимость считает программа
const WITH_VAT = ["purchase", "sale"];               // оприходование — без НДС, в основной валюте

async function documentScreen(id, newType) {
  const [products, warehouses, organizations, counterparties, currencies, rates] = await Promise.all(
    [api("GET", "/api/products"), api("GET", "/api/warehouses"), api("GET", "/api/organizations"),
     api("GET", "/api/counterparties"), api("GET", "/api/currencies"), api("GET", "/api/vat-rates")]);
  const base = currencies.find(c => c.is_base);
  const doc = id ? await api("GET", `/api/documents/${id}`) : {
    doc_type: newType, number: "", doc_date: today() + "T" + new Date().toTimeString().slice(0, 5),
    warehouse_id: selectable(warehouses)[0] && selectable(warehouses)[0].id, posted: false, lines: [],
    organization_id: selectable(organizations).length === 1 ? selectable(organizations)[0].id : null,
    currency_id: base.id, prices_include_vat: false,
  };
  const withPrices = WITH_PRICES.includes(doc.doc_type) && can("special.see_sums");
  const docOrg = organizations.find(o => o.id === doc.organization_id);
  const inClosed = !!id && docOrg && docOrg.closed_until && doc.doc_day <= docOrg.closed_until && !can("special.closed_period");
  const readOnly = !canEditDoc(doc.doc_type) || inClosed;
  const canPost = can(`${doc.doc_type}.post`), canMark = can(`${doc.doc_type}.mark`);
  const withVat = WITH_VAT.includes(doc.doc_type);
  const isReval = doc.doc_type === "revaluation";  // строки: старая и новая цена продажи
  const isPurchase = doc.doc_type === "purchase";   // номер и дата документа поставщика
  const supNumber = h("input", { value: doc.supplier_doc_number || "", size: 14, placeholder: "из накладной поставщика" });
  const supDate = h("input", { type: "date", value: doc.supplier_doc_date || "" });
  // Себестоимость расхода видна у проведённой реализации и списания.
  const showCost = !!id && doc.posted && ["sale", "issue"].includes(doc.doc_type) && can("special.see_cost");

  const number = h("input", { value: doc.number, placeholder: "присвоится при записи", disabled: true, title: doc.previous_number ? `Прежний номер: ${doc.previous_number}` : "" });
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
  const currency = h("select", {}, selectable(currencies, doc.currency_id).map(c =>
    h("option", { value: c.id, selected: c.id === doc.currency_id }, c.code + markedSuffix(c))));
  const incl = h("input", { type: "checkbox", checked: doc.prices_include_vat });
  // В новом документе «цены с НДС» подставляется из карточки контрагента, пока пользователь сам не поменял.
  let inclTouched = !!id;
  incl.addEventListener("change", () => { inclTouched = true; });
  cp.addEventListener("change", () => {
    const c = counterparties.find(x => x.id === Number(cp.value));
    if (!inclTouched && c) incl.checked = c.prices_include_vat;
  });
  const linesBody = h("tbody");
  const totals = h("div", { class: "totals" });

  const addLine = (ln = {}) => {
    const prod = h("select", {}, h("option", { value: "" }, "— товар —"),
      selectable(products, ln.product_id).map(p => h("option", { value: p.id, selected: p.id === ln.product_id },
        `${p.name} (${p.code})${markedSuffix(p)}`)));
    const qty = h("input", { type: "number", step: "0.001", min: "0", value: ln.quantity ? Number(ln.quantity) : "" });
    const price = h("input", { type: "number", step: "0.01", min: "0", value: ln.price != null ? Number(ln.price) : "" });
    const oldPrice = h("input", { type: "number", step: "0.01", min: "0", value: ln.old_price != null ? Number(ln.old_price) : "" });
    const rate = h("select", {}, h("option", { value: "" }, "по товару"),
      selectable(rates, ln.vat_rate_id).map(r => h("option", { value: r.id, selected: r.id === ln.vat_rate_id }, r.name + markedSuffix(r))));
    const amount = h("td", { class: "num" }, ln.amount != null ? fmtMoney(ln.amount) : "");
    const vatCell = h("td", { class: "num" }, ln.vat_amount != null ? fmtMoney(ln.vat_amount) : "");
    const costCell = h("td", { class: "num money" }, ln.cost != null ? fmtMoney(ln.cost) : "");
    const tr = h("tr", {}, h("td", { class: "num" }), h("td", {}, prod), h("td", {}, qty),
      isReval ? h("td", {}, oldPrice) : "", withPrices ? [h("td", {}, price), amount] : "", withVat ? [h("td", {}, rate), vatCell] : "",
      showCost ? costCell : "",
      h("td", {}, h("button", { onclick: () => { tr.remove(); renumber(); recalc(); } }, "Удалить")));
    tr.read = () => ({ product_id: Number(prod.value), quantity: qty.value,
      price: withPrices ? price.value : null, vat_rate_id: withVat && rate.value ? Number(rate.value) : null,
      ...(isReval ? { old_price: oldPrice.value } : {}) });
    // В реализации цена подставляется из цен склада (если пользователь её ещё не ввёл).
    if (doc.doc_type === "sale") prod.addEventListener("change", async () => {
      if (price.value !== "" || !prod.value || !wh.value) return;
      try {
        const sp = await api("GET", `/api/prices/sale-price?warehouse_id=${wh.value}&product_id=${prod.value}` +
          `&on=${date.value.slice(0, 10)}&prices_include_vat=${incl.checked}`);
        if (sp && price.value === "") { price.value = Number(sp.price); recalc(); }
      } catch (e) { /* цены нет — пользователь введёт сам */ }
    });
    tr.show = (l) => { amount.textContent = l ? fmtMoney(l.amount) : ""; vatCell.textContent = l ? fmtMoney(l.vat_amount) : ""; };
    linesBody.append(tr);
    renumber();
  };
  const renumber = () => [...linesBody.children].forEach((tr, i) => { tr.firstChild.textContent = i + 1; });
  doc.lines.forEach(addLine);
  if (!doc.lines.length) addLine();

  const readLines = () => [...linesBody.children].map(tr => tr.read());
  const complete = l => l.product_id && Number(l.quantity) > 0 && (!withPrices || l.price !== "") &&
    (!isReval || l.old_price !== "");
  const collect = () => {
    const lines = readLines();
    if (lines.some(l => !complete(l))) {
      throw new Error(withPrices ? "В каждой строке выберите товар, укажите количество больше нуля и цену"
        : "В каждой строке выберите товар и укажите количество больше нуля");
    }
    const body = { doc_date: date.value, warehouse_id: Number(wh.value), lines };
    if (cpLabel) {
      if (!cp.value) throw new Error(`Укажите: ${cpLabel.toLowerCase()}`);
      body.counterparty_id = Number(cp.value);
    }
    if (withVat) { body.currency_id = Number(currency.value); body.prices_include_vat = incl.checked; }
    if (isPurchase) { body.supplier_doc_number = supNumber.value.trim() || null; body.supplier_doc_date = supDate.value || null; }
    return body;
  };

  const showTotals = (d) => {
    if (!withPrices) { totals.replaceChildren(); return; }
    if (!d || d.amount == null) { totals.replaceChildren(h("span", { class: "muted" }, "Итоги появятся, когда в строках будут товар, количество и цена")); return; }
    if (isReval) {
      const loss = d.lines.reduce((s, l) => s + Number(l.loss || 0), 0);
      totals.replaceChildren(h("strong", {}, `Сумма переоценки: ${fmtMoney(d.amount)} ${d.currency}` +
        (Number(d.amount) < 0 ? " (уценка)" : "")),
        loss ? h("div", { class: "notice" }, `Уценка ниже себестоимости: потеря от обесценения ${fmtMoney(loss)} ${d.currency}. ` +
          "Эта часть не уменьшает наценку, а списывается в расходы (уменьшает себестоимость остатка).") : "");
      return;
    }
    const parts = [`Итого: ${fmtMoney(d.amount)} ${d.currency}`];
    if (withVat) parts.push(d.prices_include_vat ? `в т. ч. НДС ${fmtMoney(d.vat_amount)}` : `НДС ${fmtMoney(d.vat_amount)} (сверху)`);
    if (d.currency !== base.code) {
      const inBase = d.lines.reduce((s, l) => s + Number(l.net_base) + Number(l.vat_base), 0);
      parts.push(`курс ${fmtRate(d.currency_rate)}` + (d.currency_multiplicity > 1 ? ` за ${d.currency_multiplicity}` : "") +
        `, в ${base.code}: ${fmtMoney(inBase)}`);
    }
    const out = [h("strong", {}, parts.join(" · "))];
    if (showCost && d.lines.every(l => l.cost != null)) {
      const costSum = d.lines.reduce((s, l) => s + Number(l.cost), 0);
      const revenue = d.lines.reduce((s, l) => s + Number(l.net_base), 0);
      out.push(h("div", { class: "muted" }, `Себестоимость: ${fmtMoney(costSum)} ${base.code} · ` +
        `выручка без НДС: ${fmtMoney(revenue)} · валовая прибыль: ${fmtMoney(revenue - costSum)} ${base.code}`));
    }
    totals.replaceChildren(...out);
  };
  // Суммы и НДС считает программа (сервер) — экран только показывает результат.
  let timer = null;
  const recalc = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const rows = [...linesBody.children];
      if (!withPrices || rows.some(tr => !complete(tr.read())) || (cpLabel && !cp.value) || !org.value) {
        rows.forEach(tr => tr.show(null)); showTotals(null); return;
      }
      try {
        const d = await api("POST", "/api/documents/calculate",
          { ...collect(), doc_type: doc.doc_type, organization_id: Number(org.value) });
        rows.forEach((tr, i) => tr.show(d.lines[i]));
        showTotals(d);
      } catch (e) {
        rows.forEach(tr => tr.show(null));
        totals.replaceChildren(h("span", { class: "muted" }, "Не удалось посчитать: " + e.message));
      }
    }, 300);
  };
  linesBody.addEventListener("input", recalc);
  linesBody.addEventListener("change", recalc);
  [date, cp, currency, incl, org].forEach(el => el.addEventListener("change", recalc));

  // Возможный повторный ввод документа поставщика: программа спрашивает и только тогда сохраняет.
  const confirmDup = async (send) => {
    try { return await send(false); }
    catch (e) {
      if (!(e.data && e.data.error === "possible_duplicate")) throw e;
      if (!window.confirm(e.message)) return null;
      return await send(true);
    }
  };
  const save = (andPost) => guarded(async () => {
    const body = collect();
    let saved;
    if (id) {
      saved = await confirmDup(c => api("PUT", `/api/documents/${id}`, { ...body, confirm_duplicate: c })); // проведённый перепроводится сам
      if (!saved) return;
      if (andPost && !saved.posted) saved = await api("POST", `/api/documents/${id}/post`);
    } else {
      if (!org.value) throw new Error("Выберите организацию");
      saved = await confirmDup(c => api("POST", "/api/documents",
        { ...body, doc_type: doc.doc_type, organization_id: Number(org.value), post: andPost, confirm_duplicate: c }));
      if (!saved) return;
    }
    location.hash = `#/document/${saved.id}`;
    if (id) route();
  });
  // Переоценка: строки по изменению цен склада на дату документа (остаток на начало дня).
  const fill = () => guarded(async () => {
    if (!org.value) throw new Error("Выберите организацию");
    const rows = await api("GET", `/api/documents/revaluation-lines?organization_id=${org.value}` +
      `&warehouse_id=${wh.value}&on=${date.value.slice(0, 10)}`);
    if (!rows.length) throw new Error("На эту дату цены продажи на складе не менялись (или товара нет в остатке)");
    linesBody.replaceChildren();
    rows.forEach(addLine);
    recalc();
  });
  const unpost = () => guarded(async () => { await api("POST", `/api/documents/${id}/unpost`); route(); });
  const marked = !!doc.deletion_mark;

  app.replaceChildren(
    h("h1", {}, `${TYPES[doc.doc_type]} ${doc.number || "(новый)"} `,
      id ? statusBadge(doc) : ""),
    marked ? h("p", { class: "notice" }, "Документ помечен на удаление: его нельзя изменить или провести. " +
      "Снимите пометку, чтобы работать с ним, или удалите его в разделе «Удаление помеченных».") : "",
    id ? h("p", { class: "muted" }, `№ ${doc.day_order} в дне ${fmtDate(doc.doc_day)}` +
      (doc.previous_number ? `. Прежний номер: ${doc.previous_number} (документ перенесён в другой год)` : "")) : "",
    h("div", { class: "toolbar" }, field("Номер", number), field("Организация", org), field("Дата", date),
      cpLabel ? field(cpLabel, cp) : "", field("Склад", wh),
      isPurchase ? [field("№ документа поставщика", supNumber), field("от", supDate)] : "",
      withVat ? [field("Валюта", currency), h("label", { class: "inline" }, incl, "цены включают НДС")] : ""),
    doc.doc_type === "issue" ? h("p", { class: "muted" }, "В списании цены не указываются: себестоимость списанного товара считает программа.") : "",
    doc.doc_type === "receipt" ? h("p", { class: "muted" }, `Оприходование — в ${base.code}, без НДС; цена — учётная стоимость товара.`) : "",
    isReval ? h("p", { class: "muted" }, "Переоценка — для организаций с методом «По цене продажи». Цены продажи с НДС, " +
      `в ${base.code}; количество — остаток товара. Разница продажной стоимости идёт в торговую наценку (и НДС в ней). ` +
      "Ставьте переоценку первой в дне, до продаж по новой цене.") : "",
    h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "num" }, "№"), h("th", {}, "Товар"),
      h("th", {}, "Количество"), isReval ? h("th", {}, "Старая цена") : "",
      withPrices ? [h("th", {}, isReval ? "Новая цена" : "Цена"), h("th", { class: "num" }, "Сумма")] : "",
      withVat ? [h("th", {}, "Ставка НДС"), h("th", { class: "num" }, "НДС")] : "",
      showCost ? h("th", { class: "num" }, `Себестоимость, ${base.code}`) : "", h("th", {}, ""))), linesBody),
    totals,
    h("div", { class: "toolbar" },
      h("button", { onclick: () => addLine() }, "+ Строка"),
      isReval ? h("button", { onclick: fill }, "Заполнить по изменению цен") : "",
      h("span", { style: "flex:1" }),
      marked ? (canMark ? markButton("documents", doc) : "")
      : doc.posted
        ? [readOnly || !canPost ? "" : h("button", { class: "primary", onclick: () => save(false) }, "Записать (перепровести)"),
           canPost ? h("button", { onclick: unpost }, "Отменить проведение") : ""]
        : [readOnly ? "" : h("button", { onclick: () => save(false) }, "Записать"),
           readOnly || !canPost ? "" : h("button", { class: "primary", onclick: () => save(true) }, "Записать и провести")],
      id && !marked && canMark ? markButton("documents", doc) : "",
      id && can("history.view") ? h("button", { onclick: () => location.hash = `#/history?kind=document&id=${id}` }, "История") : "",
      h("button", { onclick: () => history.back() }, "Назад"),
    ),
    !warehouses.length || !products.length || !organizations.length
      ? h("p", { class: "muted" }, "Сначала заполните справочники «Организации», «Склады» и «Товары».") : "",
  );
  showTotals(id ? doc : null);
  if (showCost && !withPrices) {  // списание: только себестоимость
    const costSum = doc.lines.reduce((s, l) => s + Number(l.cost || 0), 0);
    totals.replaceChildren(h("strong", {}, `Себестоимость списанного: ${fmtMoney(costSum)} ${base.code}`));
  }
  if (marked || readOnly) {  // помеченный документ или нет права изменять — только просмотр
    app.querySelectorAll("input, select, button").forEach(el => {
      if (!(inClosed ? ["Назад", "История"] : ["Снять пометку", "Назад", "История", "Пометить на удаление", "Отменить проведение"]).includes(el.textContent)) el.disabled = true;
    });
    app.querySelectorAll("button").forEach(el => { if (["+ Строка", "Удалить", "Заполнить по изменению цен"].includes(el.textContent)) el.remove(); });
  }
  if (inClosed && !marked) {
    app.insertBefore(h("p", { class: "notice" }, `Период организации закрыт по ${fmtDate(docOrg.closed_until)}: ` +
      "документ можно только смотреть. Изменять его может пользователь с правом «Изменение в закрытом периоде»."), app.children[1]);
  } else if (readOnly && !marked) {
    app.insertBefore(h("p", { class: "notice" }, "Только просмотр: у вас нет права изменять " +
      `«${TYPES[doc.doc_type]}»` + (PRICED.includes(doc.doc_type) && !can("special.see_sums") ? " (в документе есть цены, а суммы вам не показываются)" : "") +
      "."), app.children[1]);
  }
}

// ---------- Остатки и обороты ----------

async function orgFilter(params) {
  const organizations = await api("GET", "/api/organizations");
  return h("select", {}, h("option", { value: "" }, "Все организации"),
    organizations.map(o => h("option", { value: o.id, selected: params.get("org") === String(o.id) }, o.name)));
}

async function balancesScreen(params) {
  const cost = can("special.see_cost");  // стоимость остатка — себестоимость
  const on = h("input", { type: "date", value: params.get("on") || today() });
  const boundary = h("select", {},
    h("option", { value: "end", selected: params.get("boundary") !== "start" }, "на конец дня"),
    h("option", { value: "start", selected: params.get("boundary") === "start" }, "на начало дня"));
  const org = await orgFilter(params);
  const rows = await api("GET", `/api/stock/balances?on=${on.value}&boundary=${boundary.value}` +
    (org.value ? `&organization_id=${org.value}` : ""));
  const reload = () => { location.hash = `#/balances?on=${on.value}&boundary=${boundary.value}&org=${org.value}`; };
  // Розница («по цене продажи»): товар учитывается в ценах продажи, наценка и НДС — по складу.
  const retail = boundary.value === "end" && can("special.see_cost") ? await api("GET", `/api/stock/retail?on=${on.value}` +
    (org.value ? `&organization_id=${org.value}` : "")) : [];
  app.replaceChildren(
    h("h1", {}, "Остатки товаров"),
    h("div", { class: "toolbar" }, field("Дата", on), field("Момент", boundary), field("Организация", org),
      h("button", { onclick: reload }, "Показать")),
    h("table", {}, h("tr", {}, h("th", {}, "Организация"), h("th", {}, "Склад"), h("th", {}, "Товар"), h("th", { class: "num" }, "Остаток"),
      cost ? [h("th", { class: "num" }, "Стоимость"), h("th", { class: "num" }, "Средняя цена")] : ""),
      rows.length ? rows.map(r => h("tr", {}, h("td", {}, r.organization), h("td", {}, r.warehouse), h("td", {}, r.product),
        h("td", { class: "num" }, fmtQty(r.balance)), cost ? [h("td", { class: "num" }, fmtMoney(r.amount)),
        h("td", { class: "num" }, Number(r.balance) && r.amount != null ? fmtMoney(r.amount / r.balance) : "")] : ""))
        : h("tr", {}, h("td", { colspan: 6, class: "muted" }, "Остатков нет"))),
    !cost ? "" : h("p", { class: "muted" }, "Стоимость — в основной валюте, по себестоимости отдельно для каждой организации и склада. " +
      "У организаций с методом «По цене продажи» — в ценах продажи (с НДС); их себестоимость — в таблице ниже."),
    retail.length ? h("div", {}, h("h2", {}, "Торговая наценка (метод «По цене продажи»)"),
      h("table", {}, h("tr", {}, h("th", {}, "Организация"), h("th", {}, "Склад"), h("th", {}, "Товар"), h("th", { class: "num" }, "В ценах продажи"),
        h("th", { class: "num" }, "НДС в них"), h("th", { class: "num" }, "Наценка"), h("th", { class: "num" }, "Себестоимость")),
        retail.map(r => h("tr", {}, h("td", {}, r.organization), h("td", {}, r.warehouse), h("td", {}, r.product),
          h("td", { class: "num" }, fmtMoney(r.retail)), h("td", { class: "num" }, fmtMoney(r.vat)),
          h("td", { class: "num" }, fmtMoney(r.margin)), h("td", { class: "num" }, fmtMoney(r.cost)))))) : "",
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
  const m = v => h("td", { class: "num money" }, fmtMoney(v));
  app.replaceChildren(
    h("h1", {}, "Остатки и обороты"),
    h("div", { class: "toolbar" }, field("С", start), field("По", end), field("Организация", org),
      h("button", { onclick: reload }, "Показать")),
    h("table", {},
      h("tr", {}, h("th", {}, "Организация"), h("th", {}, "Склад"), h("th", {}, "Товар"), h("th", { class: "num" }, "Нач. остаток"),
        h("th", { class: "num" }, "Приход"), h("th", { class: "num" }, "Расход"), h("th", { class: "num" }, "Кон. остаток")),
      rows.length ? rows.flatMap(r => {
        // Стоимость — себестоимость: без права её видеть показываем только количество.
        const cost = can("special.see_cost"), span = cost ? 2 : 1;
        return [
          h("tr", {}, h("td", { rowspan: span }, r.organization), h("td", { rowspan: span }, r.warehouse), h("td", { rowspan: span }, r.product),
            n(r.opening), n(r.receipt), n(r.expense), n(r.closing)),
          cost ? h("tr", {}, m(r.opening_amount), m(r.receipt_amount), m(r.expense_amount), m(r.closing_amount)) : ""];
      })
        : h("tr", {}, h("td", { colspan: 7, class: "muted" }, "Движений нет"))),
    can("special.see_cost") ? h("p", { class: "muted" }, "В каждой строке сверху — количество, снизу — стоимость в основной валюте.") : "",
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
    else if (parts[0] === "users") await usersScreen();
    else if (parts[0] === "user-rights") await userRightsScreen(Number(parts[1]));
    else if (parts[0] === "roles") await rolesScreen(params);
    else if (parts[0] === "who-can") await whoCanScreen();
    else if (parts[0] === "history") await historyScreen(params);
    else if (parts[0] === "approvals") await approvalsScreen();
    else if (parts[0] === "password") passwordScreen(false);
    else if (parts[0] === "currencies") await currenciesScreen();
    else if (parts[0] === "vat-rates") await vatRatesScreen();
    else if (parts[0] === "prices") await pricesScreen(params);
    else if (parts[0] === "currency") await currencyRatesScreen(Number(parts[1]));
    else if (parts[0] === "document" && parts[1] === "new") await documentScreen(null, parts[2]);
    else if (parts[0] === "document") await documentScreen(Number(parts[1]));
    else await documentsScreen(params);
    if (flash) { showInfo(flash); flash = null; }
    if (currentUser && currentUser.is_owner) {  // счётчик изменений, ждущих подтверждения
      const st = await api("GET", "/api/auth/state");
      document.querySelector("nav a[href='#/approvals']").textContent =
        "Подтверждения" + (st.pending_approvals ? ` (${st.pending_approvals})` : "");
    }
  } catch (e) { showError(e); }
}

// ---------- Вход и пользователи ----------

let currentUser = null;

function authForm(title, note, fields, button, submit) {
  const form = h("form", { class: "login" }, h("h1", {}, title), note ? h("p", { class: "muted" }, note) : "",
    fields.map(([label, input]) => field(label, input)), h("button", { class: "primary", type: "submit" }, button));
  form.addEventListener("submit", e => { e.preventDefault(); guarded(submit); });
  app.replaceChildren(form);
  setTimeout(() => fields[0][1].focus());
}

function loginScreen() {
  const login = h("input", { autocomplete: "username" });
  const pwd = h("input", { type: "password", autocomplete: "current-password" });
  authForm("Вход в программу", "", [["Логин", login], ["Пароль", pwd]], "Войти", async () => {
    await api("POST", "/api/auth/login", { login: login.value, password: pwd.value });
    startApp();
  });
}

function setupScreen() {
  const name = h("input", { autocomplete: "name" });
  const login = h("input", { autocomplete: "username", value: "admin" });
  const pwd = h("input", { type: "password", autocomplete: "new-password" });
  const pwd2 = h("input", { type: "password", autocomplete: "new-password" });
  authForm("Первый запуск", "Создайте администратора программы. Он заводит остальных пользователей и выдаёт им пароли.",
    [["Имя", name], ["Логин", login], ["Пароль (не короче 8 символов)", pwd], ["Пароль ещё раз", pwd2]],
    "Создать и войти", async () => {
      if (pwd.value !== pwd2.value) throw new Error("Пароли не совпадают");
      await api("POST", "/api/auth/setup", { login: login.value, full_name: name.value, password: pwd.value });
      startApp();
    });
}

function passwordScreen(forced) {
  const old = h("input", { type: "password", autocomplete: "current-password" });
  const pwd = h("input", { type: "password", autocomplete: "new-password" });
  const pwd2 = h("input", { type: "password", autocomplete: "new-password" });
  const fields = currentUser && !currentUser.has_password ? [] : [["Текущий пароль", old]];
  authForm("Смена пароля", forced ? "Администратор выдал вам временный пароль. Придумайте свой, чтобы продолжить." : "",
    [...fields, ["Новый пароль (не короче 8 символов)", pwd], ["Новый пароль ещё раз", pwd2]], "Сменить пароль",
    async () => {
      if (pwd.value !== pwd2.value) throw new Error("Пароли не совпадают");
      await api("POST", "/api/auth/password", { old_password: old.value, new_password: pwd.value });
      location.hash = "#/documents"; startApp();
    });
}

function showUser(state) {
  currentUser = state.user;
  document.body.classList.toggle("logged-out", !currentUser || currentUser.must_change_password);
  document.getElementById("dev-banner").hidden = !state.dev_mode;
  const vb = document.getElementById("view-banner"), va = currentUser && currentUser.viewing_as;
  vb.hidden = !va;
  vb.replaceChildren(...(va ? [`Вы смотрите программу глазами пользователя ${va.full_name}: видно только то, что видит он ` +
    "(и не больше, чем видите вы сами). Изменять ничего нельзя.",
    h("button", { onclick: () => viewAs(null) }, "Закончить просмотр")] : []));
  // Разделы без права просмотра не показываются в меню.
  const NAV = { documents: () => Object.keys(TYPES).some(t => can(`${t}.view`)), balances: () => can("stock.view"),
    turnovers: () => can("stock.view"), organizations: () => can("organizations.view"),
    counterparties: () => can("counterparties.view"), products: () => can("products.view"),
    warehouses: () => can("warehouses.view"), prices: () => can("prices.view"), currencies: () => can("currencies.view"),
    "vat-rates": () => can("vat_rates.view"), deletion: () => currentUser.rights.some(r => r.endsWith(".delete")),
    users: () => can("users.view"), roles: () => can("users.view"), history: () => can("history.view"),
    approvals: () => currentUser.is_owner || can("users.edit") || can("special.closed_period") };
  document.querySelectorAll("nav a[href^='#/']").forEach(a => {
    const check = NAV[a.getAttribute("href").slice(2)];
    a.hidden = !currentUser || (check && !check());
  });
  const appr = document.querySelector("nav a[href='#/approvals']");
  if (appr) appr.textContent = "Подтверждения" + (state.pending_approvals ? ` (${state.pending_approvals})` : "");
  const who = document.getElementById("whoami");
  who.replaceChildren(...(currentUser ? [
    currentUser.auth_kind === "domain" ? h("span", { title: "Вход паролем Windows" }, currentUser.full_name) :
      h("a", { href: "#/password", title: "Сменить пароль" }, currentUser.full_name),
    state.dev_mode ? "" : h("a", { href: "#", onclick: e => { e.preventDefault();
      guarded(async () => { await api("POST", "/api/auth/logout"); startApp(); }); } }, "Выйти"),
  ] : []));
}

async function usersScreen() {
  const [items, roles, dom] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/roles"),
    api("GET", "/api/domain-settings")]);
  const edit = can("users.edit");
  const roleName = Object.fromEntries(roles.map(r => [r.id, r.name]));
  const login = h("input", { placeholder: "логин", size: 12 });
  const name = h("input", { placeholder: "имя", size: 20 });
  const pwd = h("input", { placeholder: "временный пароль", size: 16 });
  const isDomain = h("input", { type: "checkbox", disabled: !dom,
    onchange: () => { pwd.hidden = isDomain.checked; } });
  const domainPick = h("label", { class: "inline", title: dom ? `Пароль проверяет домен ${dom.upn_suffix}` :
    "Сначала настройте вход через домен (ниже)" }, isDomain, "входит паролем Windows");
  const roleBoxes = roles.map(r => h("label", { class: "inline" }, h("input", { type: "checkbox", value: r.id }), r.name));
  const checked = boxes => boxes.map(l => l.firstChild).filter(c => c.checked).map(c => Number(c.value));
  const add = () => guarded(async () => {
    const u = await api("POST", "/api/users", { login: login.value, full_name: name.value,
      password: isDomain.checked ? null : pwd.value, domain: isDomain.checked, roles: checked(roleBoxes) });
    if (u.notice) flash = u.notice;
    await route();
  });
  const fmtTime = t => t ? fmtDate(t.slice(0, 10)) + " " + new Date(t).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "не входил";
  const rows = items.map(u => {
    const n = h("input", { value: u.full_name, size: 20 });
    const b = h("input", { type: "checkbox", checked: u.blocked });
    const np = h("input", { placeholder: "новый временный пароль", size: 18 });
    const save = () => guarded(async () => {
      await api("PUT", `/api/users/${u.id}`, { full_name: n.value, blocked: b.checked, valid_until: until.value || null });
      route();
    });
    const reset = () => guarded(async () => {
      await api("POST", `/api/users/${u.id}/password`, { password: np.value }); route();
    });
    const exceptions = Object.keys(u.overrides).length;
    const makeOwner = () => guarded(async () => { await api("POST", `/api/users/${u.id}/make-owner`); startApp(); });
    const until = h("input", { type: "date", value: u.valid_until || "", disabled: u.is_owner,
      title: u.is_owner ? "У владельца срока доступа нет" : "После этой даты войти нельзя; пусто — бессрочно" });
    const toDomain = () => guarded(async () => { await api("POST", `/api/users/${u.id}/domain-login`); route(); });
    return h("tr", { class: u.blocked ? "draft" : "" }, h("td", {}, u.login,
        u.is_owner ? h("div", {}, h("span", { class: "badge" }, "владелец")) : "",
        currentUser.is_owner && !u.is_owner && !u.blocked && u.auth_kind !== "domain" ? h("div", {}, h("button", { onclick: makeOwner,
          title: "Передать звание владельца этому пользователю" }, "Сделать владельцем")) : ""), h("td", {}, n),
      h("td", {}, u.roles.map(id => roleName[id]).join(", ") || h("span", { class: "muted" }, "нет ролей — ничего не может"),
        exceptions ? h("div", { class: "muted" }, `личных исключений: ${exceptions}`) : "",
        u.organizations.length || u.warehouses.length ? h("div", { class: "muted" },
          "доступ ограничен: " + [u.organizations.length ? `организаций ${u.organizations.length}` : "",
            u.warehouses.length ? `складов ${u.warehouses.length}` : ""].filter(Boolean).join(", ")) : "",
        h("div", {}, h("a", { href: `#/user-rights/${u.id}` }, edit ? "Роли и права…" : "Права…"),
          u.id !== currentUser.id && !u.blocked ? [" · ", h("a", { href: "#", title: "Посмотреть программу с правами этого пользователя",
            onclick: e => { e.preventDefault(); viewAs(u.id); } }, "Глазами пользователя")] : "")),
      h("td", {}, h("label", { class: "inline" }, b, "заблокирован"),
        h("div", { class: "muted" }, "доступ до ", edit ? until : (u.valid_until ? fmtDate(u.valid_until) : "бессрочно"))),
      h("td", { class: "muted" }, fmtTime(u.last_login),
        u.auth_kind === "domain" ? h("div", {}, "пароль Windows") :
          u.must_change_password ? h("div", {}, "должен сменить пароль") : "",
        u.has_password || u.auth_kind === "domain" ? "" : h("div", {}, "пароль не задан")),
      edit ? h("td", {}, h("button", { onclick: save }, "Сохранить")) : h("td"),
      edit ? h("td", {}, np, " ", h("button", { onclick: reset, title: u.auth_kind === "domain" ?
        "Перевести на пароль программы" : "" }, u.auth_kind === "domain" ? "Задать пароль программы" : "Сбросить пароль"),
        dom && u.auth_kind !== "domain" && !u.is_owner ? h("div", {}, h("button", { onclick: toDomain },
          "Перевести на пароль Windows")) : "") : h("td"));
  });
  const dUrl = h("input", { placeholder: "ldaps://dc.company.local", size: 28, value: dom ? dom.url : "" });
  const dSuffix = h("input", { placeholder: "company.local", size: 16, value: dom ? dom.upn_suffix : "" });
  const dTls = h("input", { type: "checkbox", checked: dom ? dom.starttls : false });
  const saveDomain = off => guarded(async () => {
    const r = await api("PUT", "/api/domain-settings", off ? null :
      { url: dUrl.value, upn_suffix: dSuffix.value, starttls: dTls.checked });
    if (r && r.pending) flash = r.message;
    route();
  });
  const domainBox = h("div", {}, h("h2", {}, "Вход паролем Windows (домен)"),
    h("p", { class: "muted" }, "Сотрудник входит тем же логином и паролем, что и в Windows: отдельный пароль программы не нужен. " +
      "Уволенного отключают в домене — и он теряет доступ к программе. Владелец всегда входит паролем программы, " +
      "чтобы войти и тогда, когда домен недоступен. Адрес контроллера меняется только с подтверждением владельца."),
    edit ? h("div", { class: "toolbar" }, "Контроллер ", dUrl, " домен ", dSuffix,
      h("label", { class: "inline", title: "Для адреса ldap:// — шифровать соединение командой StartTLS" }, dTls, "StartTLS"),
      h("button", { onclick: () => saveDomain(false) }, "Сохранить"),
      dom ? h("button", { onclick: () => saveDomain(true) }, "Выключить") : "")
      : h("p", {}, dom ? `Настроен: ${dom.url} (${dom.upn_suffix})` : "Не настроен"));
  app.replaceChildren(
    h("h1", {}, "Пользователи"),
    h("p", {}, h("a", { href: "#/who-can" }, "Кто что может — сводная таблица прав всех пользователей")),
    h("p", { class: "muted" }, "Новому пользователю задайте временный пароль: при первом входе программа попросит придумать свой. " +
      "Права даёт роль (можно несколько), а отдельному человеку можно разрешить или запретить что-то сверх роли. " +
      "Заблокированный пользователь не может войти, его открытые окна программы закрываются. Пользователей не удаляют: " +
      "их имена нужны в истории изменений."),
    edit ? h("div", { class: "toolbar" }, login, name, pwd, domainPick, h("div", { class: "roles-pick" }, roleBoxes),
      h("button", { class: "primary", onclick: add }, "Добавить")) : "",
    h("table", {}, h("tr", {}, h("th", {}, "Логин"), h("th", {}, "Имя"), h("th", {}, "Роли"), h("th", {}, ""),
      h("th", {}, "Последний вход"), h("th", {}, ""), h("th", {}, "Пароль")), rows),
    domainBox);
}

// «Глазами пользователя»: только просмотр, права — общие у смотрящего и выбранного.
function viewAs(userId) {
  guarded(async () => {
    await api("POST", "/api/auth/view-as", { user_id: userId });
    location.hash = userId ? "#/documents" : "#/users";
    await startApp();
  });
}

// «Кто что может»: строки — права, столбцы — пользователи.
async function whoCanScreen() {
  const [people, all, orgs, whs] = await Promise.all([api("GET", "/api/rights/matrix"), api("GET", "/api/rights"),
    api("GET", "/api/organizations"), api("GET", "/api/warehouses")]);
  const orgName = Object.fromEntries(orgs.map(o => [o.id, o.name]));
  const whName = Object.fromEntries(whs.map(w => [w.id, w.name]));
  const filter = h("select", { onchange: () => draw() }, h("option", { value: "" }, "все разделы"),
    [...new Set(all.map(r => r.section))].map(s => h("option", { value: s }, s)));
  const onlyAny = h("input", { type: "checkbox", checked: true, onchange: () => draw() });
  const holder = h("div");
  const draw = () => {
    const rows = all.filter(r => (!filter.value || r.section === filter.value)
      && (!onlyAny.checked || people.some(p => p.rights.includes(r.code))));
    let section = null;
    const body = [];
    rows.forEach(r => {
      if (r.section !== section) {
        section = r.section;
        body.push(h("tr", { class: "day" }, h("td", { colspan: people.length + 1 }, section)));
      }
      body.push(h("tr", {}, h("td", {}, r.action),
        people.map(p => h("td", { class: "center" }, p.rights.includes(r.code) ? "✓" : ""))));
    });
    const access = h("tr", {}, h("td", {}, "Доступ"), people.map(p => h("td", { class: "muted" },
      !p.organizations.length && !p.warehouses.length ? "все организации и склады" :
        [p.organizations.map(id => orgName[id] || `#${id}`).join(", "),
         p.warehouses.map(id => whName[id] || `#${id}`).join(", ")].filter(Boolean).join("; "))));
    const until = h("tr", {}, h("td", {}, "Доступ до"), people.map(p => h("td", { class: "center muted" },
      p.valid_until ? fmtDate(p.valid_until) : "бессрочно")));
    holder.replaceChildren(h("table", { class: "matrix" },
      h("tr", {}, h("th", {}, "Право"), people.map(p => h("th", {}, p.full_name,
        p.id !== currentUser.id ? h("div", {}, h("a", { href: "#", onclick: e => { e.preventDefault(); viewAs(p.id); } },
          "глазами")) : ""))),
      access, until, body));
  };
  draw();
  app.replaceChildren(h("h1", {}, "Кто что может"),
    h("p", { class: "muted" }, "Итоговые права действующих пользователей: роли вместе с личными исключениями. " +
      "Заблокированные и пользователи с истёкшим сроком доступа не показаны. «Глазами» — открыть программу так, " +
      "как её видит этот пользователь (только просмотр)."),
    h("div", { class: "toolbar" }, filter, h("label", { class: "inline" }, onlyAny, "только права, которые у кого-то есть")),
    holder);
}

// Таблица прав «раздел × действие»: строки — разделы, столбцы — действия.
function rightsTable(all, cell) {
  const sections = [...new Set(all.map(r => r.section))];
  const actions = ["view", "edit", "post", "mark", "delete"];
  const ACT = { view: "Смотреть", edit: "Создавать и изменять", post: "Проводить", mark: "Помечать на удаление", delete: "Удалять помеченные" };
  const byCode = Object.fromEntries(all.map(r => [r.code, r]));
  const rows = sections.filter(s => s !== "Особые права").map(sec => {
    const code = all.find(r => r.section === sec).code.split(".")[0];
    return h("tr", {}, h("td", {}, sec), actions.map(a => h("td", { class: "center" },
      byCode[`${code}.${a}`] ? cell(`${code}.${a}`) : "")));
  });
  const special = all.filter(r => r.section === "Особые права").map(r =>
    h("tr", {}, h("td", {}, r.action), h("td", { class: "center" }, cell(r.code)), h("td", { colspan: 4 })));
  return h("table", { class: "rights" }, h("tr", {}, h("th", {}, "Раздел"), actions.map(a => h("th", {}, ACT[a]))), rows,
    h("tr", { class: "day" }, h("td", { colspan: 6 }, "Особые права")), special);
}

async function userRightsScreen(userId) {
  const [items, roles, all, orgs, whs] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/roles"),
    api("GET", "/api/rights"), api("GET", "/api/organizations"), api("GET", "/api/warehouses")]);
  const u = items.find(x => x.id === userId);
  // Доступ по организациям и складам: ничего не отмечено — доступны все.
  const scopeBoxes = (list, chosen) => list.map(x => h("label", { class: "inline" },
    h("input", { type: "checkbox", value: x.id, checked: chosen.includes(x.id), disabled: !can("users.edit") }), x.name));
  const orgBoxes = scopeBoxes(orgs, u.organizations), whBoxes = scopeBoxes(whs, u.warehouses);
  const picked = boxes => boxes.map(l => l.firstChild).filter(c => c.checked).map(c => Number(c.value));
  const edit = can("users.edit");
  const roleBoxes = roles.map(r => h("label", { class: "inline" },
    h("input", { type: "checkbox", value: r.id, checked: u.roles.includes(r.id), disabled: !edit }), r.name));
  const overrides = { ...u.overrides };
  const fromRoles = () => {
    const ids = roleBoxes.map(l => l.firstChild).filter(c => c.checked).map(c => Number(c.value));
    return new Set(roles.filter(r => ids.includes(r.id)).flatMap(r => r.rights));
  };
  // Ячейка: «по роли» (✓ или пусто) или личное «разрешено» / «запрещено» — выбор из списка.
  const cell = code => {
    const sel = h("select", { disabled: !edit, class: "right-cell" },
      h("option", { value: "" }, "по роли"), h("option", { value: "1" }, "разрешить"), h("option", { value: "0" }, "запретить"));
    sel.value = code in overrides ? (overrides[code] ? "1" : "0") : "";
    const mark = h("span", { class: "right-mark" });
    const paint = () => {
      const role = fromRoles().has(code);
      const on = sel.value === "" ? role : sel.value === "1";
      mark.textContent = on ? "✓" : "—";
      mark.className = "right-mark " + (on ? "on" : "off") + (sel.value !== "" ? " personal" : "");
      sel.options[0].textContent = role ? "по роли: есть" : "по роли: нет";
    };
    sel.addEventListener("change", () => { if (sel.value === "") delete overrides[code]; else overrides[code] = sel.value === "1"; paint(); });
    cell.painters.push(paint);
    paint();
    return h("div", { class: "right-wrap" }, mark, sel);
  };
  cell.painters = [];
  roleBoxes.forEach(l => l.firstChild.addEventListener("change", () => cell.painters.forEach(p => p())));
  const save = () => guarded(async () => {
    const ids = roleBoxes.map(l => l.firstChild).filter(c => c.checked).map(c => Number(c.value));
    await api("PUT", `/api/users/${u.id}/access`, { roles: ids, overrides,
      organizations: picked(orgBoxes), warehouses: picked(whBoxes) });
    location.hash = "#/users";
  });
  app.replaceChildren(
    h("h1", {}, `Права: ${u.full_name} (${u.login})`),
    h("p", { class: "muted" }, "Отметьте роли. В таблице ✓ — право есть. Отдельному человеку можно разрешить или запретить право " +
      "сверх его ролей (выделено цветом) — без создания новой роли. Если нет права «Смотреть» раздел, остальные права в нём не действуют. " +
      "Без права видеть суммы не видна и себестоимость, а документы с ценами нельзя изменять."),
    h("div", { class: "roles-pick" }, roleBoxes),
    rightsTable(all, cell),
    h("h2", {}, "Доступ по организациям и складам"),
    h("p", { class: "muted" }, "Ничего не отмечено — доступны все. Если отмечено, пользователь видит и меняет документы, " +
      "остатки и обороты только этих организаций и складов. Новая организация или склад у такого пользователя сами не появятся."),
    h("div", { class: "toolbar" }, field("Организации", h("div", { class: "roles-pick" }, orgBoxes)),
      field("Склады", h("div", { class: "roles-pick" }, whBoxes))),
    h("div", { class: "toolbar" }, edit ? h("button", { class: "primary", onclick: save }, "Сохранить") : "",
      h("button", { onclick: () => location.hash = "#/users" }, "Назад")));
}

async function rolesScreen(params) {
  const [roles, all] = await Promise.all([api("GET", "/api/roles"), api("GET", "/api/rights")]);
  const edit = can("users.edit");
  const current = roles.find(r => r.id === Number(params.get("id"))) || roles[0];
  const have = new Set(current.rights);
  const name = h("input", { value: current.name, size: 30, disabled: !edit });
  const cell = code => {
    const box = h("input", { type: "checkbox", checked: have.has(code), disabled: !edit });
    box.addEventListener("change", () => box.checked ? have.add(code) : have.delete(code));
    return box;
  };
  const save = () => guarded(async () => { await api("PUT", `/api/roles/${current.id}`, { name: name.value, rights: [...have] }); route(); });
  const reset = () => guarded(async () => { await api("POST", `/api/roles/${current.id}/reset`); route(); });
  const copy = () => guarded(async () => {
    const r = await api("POST", "/api/roles", { name: `${current.name} (копия)`, rights: [...have], description: current.description });
    location.hash = `#/roles?id=${r.id}`;
  });
  const del = () => guarded(async () => { await api("DELETE", `/api/roles/${current.id}`); location.hash = "#/roles"; });
  app.replaceChildren(
    h("h1", {}, "Роли"),
    h("p", { class: "muted" }, "Готовые роли можно менять; «Вернуть как было» восстанавливает исходный набор. " +
      "Чтобы сделать похожую роль, скопируйте готовую и измените копию."),
    h("div", { class: "toolbar" }, roles.map(r => h("button", { class: r.id === current.id ? "primary" : "",
      onclick: () => location.hash = `#/roles?id=${r.id}` }, r.name + (r.users ? ` (${r.users})` : "")))),
    h("h2", {}, current.name, current.changed ? h("span", { class: "badge draft" }, " изменена") : ""),
    h("p", { class: "muted" }, current.description),
    edit ? h("div", { class: "toolbar" }, field("Название", name)) : "",
    rightsTable(all, cell),
    edit ? h("div", { class: "toolbar" },
      h("button", { class: "primary", onclick: save }, "Сохранить"),
      current.builtin && current.changed ? h("button", { onclick: reset }, "Вернуть как было") : "",
      h("button", { onclick: copy }, "Скопировать в новую роль"),
      current.builtin ? "" : h("button", { onclick: del }, "Удалить роль")) : "");
}

// ---------- История изменений ----------

const EVENTS = {
  login: "Вход", login_failed: "Неудачный вход", logout: "Выход",
  user_created: "Новый пользователь", user_changed: "Изменён пользователь", user_blocked: "Заблокирован",
  user_unblocked: "Разблокирован", password_reset: "Сброшен пароль", password_changed: "Сменён пароль",
  access_changed: "Изменены права", role_created: "Новая роль", role_changed: "Изменена роль", role_deleted: "Удалена роль",
  closed_until_changed: "Дата запрета изменения", login_kind_changed: "Вход паролем Windows",
  domain_settings_changed: "Настройки входа через домен", view_as_started: "Просмотр глазами пользователя",
  view_as_ended: "Конец просмотра глазами пользователя", login_slowed: "Подбор пароля",
  doc_created: "Создан", doc_changed: "Изменён", doc_posted: "Проведён", doc_unposted: "Отменено проведение",
  doc_marked: "Помечен на удаление", doc_unmarked: "Снята пометка", doc_deleted: "Удалён", doc_moved: "Переставлен в дне",
  catalog_created: "Создан", catalog_changed: "Изменён", catalog_marked: "Помечен на удаление",
  catalog_unmarked: "Снята пометка", catalog_deleted: "Удалён",
  rate_set: "Курс", rate_deleted: "Удалён курс", price_set: "Цена", price_deleted: "Удалена цена",
  export: "Выгрузка", print: "Печать",
};
const KINDS = { document: "Документ", user: "Пользователь", role: "Роль", organization: "Организация",
  counterparty: "Контрагент", product: "Товар", warehouse: "Склад", currency: "Валюта", vat_rate: "Ставка НДС",
  price_kind: "Вид цен", price: "Цена", settings: "Настройки" };
const FIELDS = { doc_date: "дата", warehouse_id: "склад", counterparty_id: "контрагент", currency_id: "валюта",
  prices_include_vat: "цены с НДС", supplier_doc_number: "№ документа поставщика", supplier_doc_date: "дата документа поставщика",
  number: "номер", amount: "сумма", vat_amount: "НДС", posted: "проведён", product_id: "товар", quantity: "количество",
  price: "цена", old_price: "старая цена", vat_rate_id: "ставка НДС", name: "наименование", code: "код",
  full_name: "имя", blocked: "заблокирован", roles: "роли", overrides: "личные исключения",
  organizations: "организации", warehouses: "склады", closed_until: "дата запрета", rights: "права",
  vat_payer: "плательщик НДС", cost_method: "себестоимость", prefix: "префикс", rate: "курс", multiplicity: "кратность" };

// Названия вместо внутренних номеров: товар, склад, роль… (что пользователь может видеть).
async function historyNames() {
  const get = async (url, key) => { try { return Object.fromEntries((await api("GET", url)).map(x => [x.id, x[key || "name"]])); } catch { return {}; } };
  const [product_id, warehouse_id, counterparty_id, currency_id, vat_rate_id, roles, organizations] = await Promise.all([
    get("/api/products"), get("/api/warehouses"), get("/api/counterparties"), get("/api/currencies", "code"),
    get("/api/vat-rates"), can("users.view") ? get("/api/roles") : {}, get("/api/organizations")]);
  return { product_id, warehouse_id, counterparty_id, currency_id, vat_rate_id, roles, organizations, warehouses: warehouse_id };
}
let NAMES = {};

function changeText(c) {
  const named = (f, x) => NAMES[f] && x != null ? (Array.isArray(x) ? x.map(i => NAMES[f][i] || i).join(", ") : NAMES[f][x] || x) : x;
  const v = x => x === null || x === undefined || x === "" || (Array.isArray(x) && !x.length) ? "пусто"
    : x === true ? "да" : x === false ? "нет" : typeof x === "object" ? JSON.stringify(x) : String(x);
  if (c.added) return `строка ${c.line} добавлена`;
  if (c.removed) return `строка ${c.line} удалена`;
  return (c.line ? `строка ${c.line}, ` : "") + `${FIELDS[c.field] || c.field}: ${v(named(c.field, c.old))} → ${v(named(c.field, c.new))}`;
}

async function historyScreen(params) {
  const start = h("input", { type: "date", value: params.get("start") || monthStart() });
  const end = h("input", { type: "date", value: params.get("end") || today() });
  const kind = params.get("kind"), id = params.get("id");
  const q = kind ? `object_kind=${kind}&object_id=${id}` : `start=${start.value}&end=${end.value}`;
  const [events, names] = await Promise.all([api("GET", `/api/history?${q}`), historyNames()]);
  NAMES = names;
  const reload = () => { location.hash = `#/history?start=${start.value}&end=${end.value}`; };
  const fmtAt = t => fmtDate(t.slice(0, 10)) + " " + new Date(t).toLocaleTimeString("ru-RU");
  app.replaceChildren(
    h("h1", {}, kind ? `История: ${events[0] ? events[0].object_name : ""}` : "История изменений"),
    kind ? h("p", {}, h("a", { href: "#/history" }, "Вся история")) :
      h("div", { class: "toolbar" }, field("С", start), field("По", end), h("button", { onclick: reload }, "Показать")),
    h("p", { class: "muted" }, "История ведётся всегда и только дополняется: изменить или удалить запись нельзя. " +
      "Показаны последние 500 событий, новые сверху."),
    h("table", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Кто"), h("th", {}, "Что"), h("th", {}, "Объект"), h("th", {}, "Подробности")),
      events.length ? events.map(e => h("tr", { class: e.event === "login_failed" ? "marked-red" : "" },
        h("td", {}, fmtAt(e.at)), h("td", {}, e.user_login || h("span", { class: "muted" }, "—"),
          e.client_addr ? h("div", { class: "muted" }, e.client_addr) : ""),
        h("td", {}, EVENTS[e.event] || e.event, e.closed_period ? h("div", { class: "badge deleted" }, "закрытый период") : ""),
        h("td", {}, e.object_kind ? `${KINDS[e.object_kind] || e.object_kind}: ` : "",
          e.object_kind === "document" && e.event !== "doc_deleted" ? h("a", { href: `#/document/${e.object_id}` }, e.object_name || "") : (e.object_name || "")),
        h("td", { class: "muted" },
          e.details.login ? h("div", {}, `введён логин: ${e.details.login}`) : "",
          (e.details.changes || []).map(c => h("div", {}, changeText(c))))))
      : h("tr", {}, h("td", { colspan: 5, class: "muted" }, "Событий нет"))));
}

// ---------- Подтверждение владельцем ----------

async function approvalsScreen() {
  const items = await api("GET", "/api/approvals");
  const owner = currentUser.is_owner;
  const STATUS = { pending: "ждёт подтверждения", approved: "подтверждено", rejected: "отклонено", cancelled: "отозвано" };
  const act = (url, body) => () => guarded(async () => { await api("POST", url, body); await startApp(); });
  app.replaceChildren(
    h("h1", {}, "Подтверждения"),
    h("p", { class: "muted" }, owner
      ? "Опасные изменения, которые сделал не владелец (права и роли, дата запрета изменения, сброс пароля), " +
        "вступают в силу только после вашего подтверждения."
      : "Ваши изменения, которые ждут подтверждения владельцем. Пока владелец не подтвердил, они не действуют."),
    h("table", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Кто предложил"), h("th", {}, "Что"), h("th", {}, "Состояние"), h("th", {}, "")),
      items.length ? items.map(c => {
        const reason = h("input", { placeholder: "причина отказа", size: 18 });
        return h("tr", { class: c.status === "pending" ? "" : "draft" },
          h("td", {}, fmtDate(c.created_at.slice(0, 10)) + " " + new Date(c.created_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })),
          h("td", {}, c.requested_by_name), h("td", {}, c.summary),
          h("td", {}, STATUS[c.status], c.decided_by_name && c.status !== "cancelled" ? h("div", { class: "muted" }, c.decided_by_name) : "",
            c.reason ? h("div", { class: "muted" }, c.reason) : ""),
          h("td", {}, c.status !== "pending" ? "" : owner
            ? [h("button", { class: "primary", onclick: act(`/api/approvals/${c.id}/approve`) }, "Подтвердить"), " ", reason, " ",
               h("button", { onclick: () => act(`/api/approvals/${c.id}/reject`, { reason: reason.value })() }, "Отклонить")]
            : h("button", { onclick: act(`/api/approvals/${c.id}/reject`, {}) }, "Отозвать")));
      }) : h("tr", {}, h("td", { colspan: 5, class: "muted" }, "Изменений нет"))));
}

async function startApp() {
  showError(null);
  try {
    const state = await api("GET", "/api/auth/state");
    showUser(state);
    if (state.setup_needed) return setupScreen();
    if (!state.user) return loginScreen();
    if (state.user.must_change_password) return passwordScreen(true);
    route();
  } catch (e) { showError(e); }
}

window.addEventListener("hashchange", () => currentUser && route());
startApp();
