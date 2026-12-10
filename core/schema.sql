-- Схема прототипа ядра. Все таблицы создаются заново функцией core.db.create_schema().

-- Валюты. Основная валюта учёта задаётся страной установки (settings.base_currency).
CREATE TABLE catalog_currency (
    id       bigserial PRIMARY KEY,
    code     char(3) NOT NULL UNIQUE,        -- ISO 4217: UAH, EUR, USD
    name     text NOT NULL,
    decimals smallint NOT NULL DEFAULT 2 CHECK (decimals BETWEEN 0 AND 4),
    deletion_mark boolean NOT NULL DEFAULT false
);

-- Курсы валют к основной: rate основной валюты за multiplicity единиц валюты.
-- Курс действует с rate_date до следующей записи.
CREATE TABLE currency_rate (
    currency_id  bigint NOT NULL REFERENCES catalog_currency(id) ON DELETE CASCADE,
    rate_date    date NOT NULL,
    rate         numeric(18,6) NOT NULL CHECK (rate > 0),
    multiplicity integer NOT NULL DEFAULT 1 CHECK (multiplicity > 0),
    PRIMARY KEY (currency_id, rate_date)
);

-- Ставки НДС. Начальный набор — по стране установки; процент и вид после создания не меняются.
-- kind: rate — процент; exempt — «Не облагается»; not_payer — «Без НДС» (продавец не плательщик).
CREATE TABLE catalog_vat_rate (
    id          bigserial PRIMARY KEY,
    name        varchar(50) NOT NULL,
    kind        varchar(10) NOT NULL CHECK (kind IN ('rate', 'exempt', 'not_payer')),
    percent     numeric(5,2) CHECK ((kind = 'rate') = (percent IS NOT NULL)),
    active_from date,
    active_to   date,
    is_default  boolean NOT NULL DEFAULT false,
    deletion_mark boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX catalog_vat_rate_default ON catalog_vat_rate (is_default) WHERE is_default;

-- Виды цен (как в 1С): «Розничная», «Оптовая»... includes_vat — цены этого вида указаны с НДС.
CREATE TABLE catalog_price_kind (
    id           bigserial PRIMARY KEY,
    name         varchar(50) NOT NULL UNIQUE,
    includes_vat boolean NOT NULL DEFAULT true,
    is_default   boolean NOT NULL DEFAULT false,
    deletion_mark boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX catalog_price_kind_default ON catalog_price_kind (is_default) WHERE is_default;

-- Справочник «Товары». vat_rate_id — ставка НДС по умолчанию (пусто — общая ставка по умолчанию).
CREATE TABLE catalog_product (
    id          bigserial PRIMARY KEY,
    code        varchar(20)  NOT NULL UNIQUE,
    name        varchar(150) NOT NULL,
    vat_rate_id bigint REFERENCES catalog_vat_rate(id),
    deletion_mark boolean NOT NULL DEFAULT false
);

-- Справочник «Склады». price_kind_id — по каким ценам продаёт этот склад (магазин);
-- пусто — вид цен по умолчанию.
CREATE TABLE catalog_warehouse (
    id          bigserial PRIMARY KEY,
    code        varchar(20)  NOT NULL UNIQUE,
    name        varchar(150) NOT NULL,
    price_kind_id bigint REFERENCES catalog_price_kind(id),
    deletion_mark boolean NOT NULL DEFAULT false
);

-- Справочник «Организации». Префикс организации входит в номера её документов (КЛ-ПН-2026-000015).
-- Префикс уникален; после первого документа организации не меняется (проверяет ядро).
CREATE TABLE catalog_organization (
    id          bigserial PRIMARY KEY,
    name        varchar(150) NOT NULL,
    prefix      varchar(3)   NOT NULL UNIQUE,
    vat_payer   boolean      NOT NULL DEFAULT true,  -- плательщик НДС
    -- Метод оценки выбытия запасов (учётная политика): average — средневзвешенная, fifo — ФИФО,
    -- retail — по цене продажи (розница: товар учитывается в ценах продажи, наценка отдельно).
    cost_method varchar(10)  NOT NULL DEFAULT 'average' CHECK (cost_method IN ('average', 'fifo', 'retail')),
    deletion_mark boolean NOT NULL DEFAULT false,
    -- Дата запрета изменения: документы по эту дату включительно меняются только с правом
    -- «Изменение в закрытом периоде». NULL — период не закрыт.
    closed_until date
);

-- Справочник «Контрагенты»: поставщики и покупатели (один справочник для всех ролей).
-- country — страна регистрации (ISO 3166-1, две латинские буквы).
-- code — обязателен. Резидент страны установки (Украина): ЄДРПОУ (8 цифр) или РНОКПП (10 цифр)
-- с проверкой контрольной цифры. Иностранец: налоговый номер своей страны, без такой проверки.
CREATE TABLE catalog_counterparty (
    id          bigserial PRIMARY KEY,
    name        varchar(150) NOT NULL,
    country     char(2)      NOT NULL,
    code        varchar(20)  NOT NULL,
    -- Как обычно указаны цены в документах с этим контрагентом (подставляется в новый документ).
    prices_include_vat boolean NOT NULL DEFAULT false,
    deletion_mark boolean NOT NULL DEFAULT false
);
-- Код не уникален: повтор допускается только с подтверждением пользователя (проверяет ядро).
CREATE INDEX catalog_counterparty_code ON catalog_counterparty (country, code);

-- Документы. Шапка общая для приходов и расходов, вид хранится в doc_type.
-- Порядок документов: день (doc_day), затем порядковый номер в дне (day_order).
-- Время в doc_date и внутренний id порядок не определяют.
CREATE TABLE document (
    id          bigserial PRIMARY KEY,
    -- purchase — поступление от поставщика, sale — реализация покупателю (контрагент обязателен);
    -- receipt — оприходование, issue — списание (без контрагента);
    -- revaluation — переоценка товаров в рознице (метод «по цене продажи», без контрагента).
    doc_type    varchar(20) NOT NULL CHECK (doc_type IN ('purchase', 'sale', 'receipt', 'issue', 'revaluation')),
    number      varchar(30) NOT NULL,
    previous_number varchar(30),  -- номер до переноса документа в другой год
    organization_id bigint  NOT NULL REFERENCES catalog_organization(id),
    counterparty_id bigint  REFERENCES catalog_counterparty(id),  -- поставщик / покупатель
    CONSTRAINT document_counterparty_by_type CHECK (
        (doc_type IN ('purchase', 'sale')) = (counterparty_id IS NOT NULL)),
    doc_date    timestamp   NOT NULL,
    doc_day     date        GENERATED ALWAYS AS (doc_date::date) STORED,
    day_order   integer     NOT NULL CHECK (day_order > 0),
    warehouse_id bigint     NOT NULL REFERENCES catalog_warehouse(id),
    posted      boolean     NOT NULL DEFAULT false,
    -- Валюта документа и курс, по которому считались суммы в основной валюте.
    currency_id bigint      NOT NULL REFERENCES catalog_currency(id),
    currency_rate numeric(18,6) NOT NULL DEFAULT 1,
    currency_multiplicity integer NOT NULL DEFAULT 1,
    prices_include_vat boolean NOT NULL DEFAULT false,
    amount      numeric(15,2),  -- итог документа (с НДС); у списания нет сумм
    -- Только в поступлении: номер и дата документа поставщика (из его накладной).
    supplier_doc_number varchar(50),
    supplier_doc_date date,
    CONSTRAINT document_supplier_doc_purchase CHECK (
        doc_type = 'purchase' OR (supplier_doc_number IS NULL AND supplier_doc_date IS NULL)),
    vat_amount  numeric(15,2),
    -- Пометка на удаление: помеченный документ не проведён и не может быть проведён.
    deletion_mark boolean   NOT NULL DEFAULT false,
    CONSTRAINT document_marked_not_posted CHECK (NOT (deletion_mark AND posted)),
    UNIQUE (doc_type, number),
    -- DEFERRABLE: при перестановке номера временно совпадают внутри транзакции.
    CONSTRAINT document_day_order_uq UNIQUE (doc_day, day_order) DEFERRABLE INITIALLY IMMEDIATE
);

-- Табличная часть «Товары» документа.
CREATE TABLE document_line (
    document_id bigint  NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    line_no     integer NOT NULL,
    product_id  bigint  NOT NULL REFERENCES catalog_product(id),
    quantity    numeric(15,3) NOT NULL CHECK (quantity > 0),
    -- Цена и суммы (в валюте документа); у списания пусто — себестоимость считает программа.
    price       numeric(18,4) CHECK (price >= 0),  -- в переоценке — новая цена продажи
    old_price   numeric(18,4) CHECK (old_price >= 0),  -- только в переоценке: старая цена продажи
    -- Только в переоценке: часть уценки ниже себестоимости — потеря от обесценения (в основной валюте).
    loss        numeric(15,2),
    vat_rate_id bigint REFERENCES catalog_vat_rate(id),
    amount      numeric(15,2),  -- количество × цена (с НДС или без — как цены в документе)
    vat_amount  numeric(15,2),
    net_amount  numeric(15,2),  -- без НДС
    net_base    numeric(15,2),  -- без НДС, в основной валюте
    vat_base    numeric(15,2),  -- НДС в основной валюте
    PRIMARY KEY (document_id, line_no)
);

-- Регистр накопления «Остатки товаров», вид — остатки.
-- Измерения: организация, склад, товар. Ресурс: количество.
-- Каждая строка — движение, принадлежит документу-регистратору.
CREATE TABLE reg_stock_movement (
    recorder_id  bigint    NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    line_no      integer   NOT NULL,
    period       date      NOT NULL,  -- день документа
    movement     varchar(7) NOT NULL CHECK (movement IN ('receipt', 'expense')),
    organization_id bigint NOT NULL REFERENCES catalog_organization(id),
    warehouse_id bigint    NOT NULL REFERENCES catalog_warehouse(id),
    product_id   bigint    NOT NULL REFERENCES catalog_product(id),
    -- 0 — только изменение стоимости без количества (переоценка в рознице).
    quantity     numeric(15,3) NOT NULL CHECK (quantity >= 0),
    -- Стоимость в основной валюте. У организаций «по цене продажи» — в ценах продажи (с НДС). Приход — из документа; расход — по средней себестоимости
    -- на момент документа (считает регистр, пересчитывает при изменениях задним числом).
    amount       numeric(15,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (recorder_id, line_no)
);
CREATE INDEX reg_stock_movement_dims ON reg_stock_movement (organization_id, warehouse_id, product_id, period);
-- Для отчётов «по складу и товару без организации» (итог по всем организациям).
CREATE INDEX reg_stock_movement_wh_pr ON reg_stock_movement (warehouse_id, product_id, period);
CREATE INDEX reg_stock_movement_period ON reg_stock_movement (period);

-- Регистр «Торговая наценка» (метод «по цене продажи», аналог счёта 285 в Украине).
-- По строке на строку документа организации-розницы: НДС и наценка в продажной стоимости товара.
-- Продажная стоимость — в reg_stock_movement.amount той же строки; себестоимость = продажная − НДС − наценка.
-- Приход и переоценка — из документа; расход — по среднему проценту наценки товара на складе за месяц
-- (считает регистр, пересчитывает при изменениях задним числом).
CREATE TABLE reg_retail_movement (
    recorder_id  bigint    NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    line_no      integer   NOT NULL,
    period       date      NOT NULL,
    kind         varchar(11) NOT NULL CHECK (kind IN ('receipt', 'expense', 'revaluation')),
    organization_id bigint NOT NULL REFERENCES catalog_organization(id),
    warehouse_id bigint    NOT NULL REFERENCES catalog_warehouse(id),
    product_id   bigint    NOT NULL REFERENCES catalog_product(id),
    vat          numeric(15,2) NOT NULL DEFAULT 0,
    margin       numeric(15,2) NOT NULL DEFAULT 0,
    -- Переоценка: уценка ниже себестоимости — потеря от обесценения (уменьшает себестоимость остатка).
    loss         numeric(15,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (recorder_id, line_no)
);
CREATE INDEX reg_retail_movement_dims ON reg_retail_movement (organization_id, warehouse_id, product_id, period);

-- Итоги регистра по месяцам: приход и расход за месяц по организации, складу и товару.
-- Обновляются в той же транзакции, что и движения. Позволяют получить остаток
-- на любую дату, не суммируя всю историю: итоги прошлых месяцев + движения
-- текущего месяца до нужного дня.
CREATE TABLE reg_stock_totals (
    month        date   NOT NULL,  -- первое число месяца
    organization_id bigint NOT NULL REFERENCES catalog_organization(id),
    warehouse_id bigint NOT NULL REFERENCES catalog_warehouse(id),
    product_id   bigint NOT NULL REFERENCES catalog_product(id),
    receipt      numeric(18,3) NOT NULL DEFAULT 0,
    expense      numeric(18,3) NOT NULL DEFAULT 0,
    receipt_amount numeric(18,2) NOT NULL DEFAULT 0,
    expense_amount numeric(18,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (organization_id, warehouse_id, product_id, month)
);
CREATE INDEX reg_stock_totals_wh_pr ON reg_stock_totals (warehouse_id, product_id, month);

-- Цены товаров по видам цен. Цена действует с price_date до следующей записи. В основной валюте.
CREATE TABLE product_price (
    price_kind_id bigint NOT NULL REFERENCES catalog_price_kind(id) ON DELETE CASCADE,
    product_id    bigint NOT NULL REFERENCES catalog_product(id) ON DELETE CASCADE,
    price_date    date   NOT NULL,
    price         numeric(18,4) NOT NULL CHECK (price >= 0),
    PRIMARY KEY (price_kind_id, product_id, price_date)
);

-- Настройки установки (страна и т. п.). Задаются при создании базы.
CREATE TABLE settings (
    key   varchar(50) PRIMARY KEY,
    value text NOT NULL
);

-- Счётчики номеров документов по префиксу (например, «КЛ-ПР» -> 15).
-- Нужны, чтобы не искать максимальный номер среди всех документов при каждом создании.
CREATE TABLE document_number_counter (
    prefix varchar(20) PRIMARY KEY,
    last   bigint NOT NULL
);

-- Пользователи программы. Логин уникален без учёта регистра.
-- password_hash: пароль программы (scrypt); NULL — пароль не задан (вход только паролем домена
-- или в режиме разработки).
CREATE TABLE app_user (
    id            bigserial PRIMARY KEY,
    login         varchar(64)  NOT NULL CHECK (login <> ''),
    full_name     varchar(150) NOT NULL CHECK (full_name <> ''),
    password_hash text,
    blocked       boolean NOT NULL DEFAULT false,
    is_owner      boolean NOT NULL DEFAULT false,  -- владелец: подтверждает опасные действия
    auth_kind     varchar(10) NOT NULL DEFAULT 'local' CHECK (auth_kind IN ('local', 'domain')),
    must_change_password boolean NOT NULL DEFAULT false,
    valid_until   date,  -- временный доступ (например, аудитор): после этой даты войти нельзя
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login    timestamptz
);
CREATE UNIQUE INDEX app_user_login ON app_user (lower(login));
CREATE UNIQUE INDEX app_user_one_owner ON app_user (is_owner) WHERE is_owner;

-- Сеансы входа. Хранится только хеш ключа сеанса: утечка таблицы не даёт войти.
CREATE TABLE user_session (
    token_hash bytea PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen  timestamptz NOT NULL DEFAULT now(),
    -- «Глазами пользователя»: сеанс показывает программу с правами этого пользователя
    -- (пересечёнными со своими), только просмотр.
    view_as    bigint REFERENCES app_user(id) ON DELETE SET NULL
);
CREATE INDEX user_session_user ON user_session (user_id);

-- Роли и права. Право — «раздел.действие» (например sale.post), список — core/rights.py.
-- code — у готовых ролей (для «Вернуть как было»), у созданных пользователями — NULL.
CREATE TABLE role (
    id          bigserial PRIMARY KEY,
    code        varchar(30) UNIQUE,
    name        varchar(100) NOT NULL CHECK (name <> ''),
    description text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX role_name ON role (lower(name));

CREATE TABLE role_right (
    role_id    bigint NOT NULL REFERENCES role(id) ON DELETE CASCADE,
    right_code varchar(50) NOT NULL,
    PRIMARY KEY (role_id, right_code)
);

-- Роли пользователя (может быть несколько) и личные исключения поверх ролей.
CREATE TABLE user_role (
    user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    role_id bigint NOT NULL REFERENCES role(id),
    PRIMARY KEY (user_id, role_id)
);

CREATE TABLE user_right (
    user_id    bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    right_code varchar(50) NOT NULL,
    allowed    boolean NOT NULL,  -- true — разрешить сверх ролей, false — запретить
    PRIMARY KEY (user_id, right_code)
);

-- Доступ пользователя по организациям и складам. Нет строк — доступны все (по умолчанию).
CREATE TABLE user_organization (
    user_id         bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    organization_id bigint NOT NULL REFERENCES catalog_organization(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, organization_id)
);
CREATE TABLE user_warehouse (
    user_id      bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    warehouse_id bigint NOT NULL REFERENCES catalog_warehouse(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, warehouse_id)
);

-- История изменений (позиция 4, шаг 5): кто, когда, что, было → стало. Только добавление:
-- изменить или удалить запись нельзя даже через базу (триггеры ниже). Цепочку подписей
-- над записями добавляет раздел «Защита программы».
CREATE TABLE audit_log (
    id              bigserial PRIMARY KEY,
    at              timestamptz NOT NULL DEFAULT now(),
    user_id         bigint REFERENCES app_user(id),
    user_login      varchar(64),
    client_addr     varchar(64),
    event           varchar(40) NOT NULL,
    object_kind     varchar(30),
    object_id       bigint,
    object_name     text,
    organization_id bigint,
    closed_period   boolean NOT NULL DEFAULT false,
    details         jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_log_object ON audit_log (object_kind, object_id, id);
CREATE INDEX audit_log_at ON audit_log (at);
CREATE INDEX audit_log_user ON audit_log (user_id, id);

CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'История изменений только дополняется: изменять и удалять записи нельзя';
END $$;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only();

-- Опасные действия администратора ждут подтверждения владельца (требование «Защиты программы»,
-- Андрей 10.12.2026): права и роли, дата запрета изменения, сброс пароля.
CREATE TABLE pending_change (
    id           bigserial PRIMARY KEY,
    created_at   timestamptz NOT NULL DEFAULT now(),
    requested_by bigint NOT NULL REFERENCES app_user(id),
    kind         varchar(30) NOT NULL,   -- access | role | closed_until | password_reset
    target_id    bigint NOT NULL,
    payload      jsonb NOT NULL,         -- пароль — только хеш
    summary      text NOT NULL,
    status       varchar(10) NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    decided_by   bigint REFERENCES app_user(id),
    decided_at   timestamptz,
    reason       text
);
CREATE INDEX pending_change_status ON pending_change (status, id);

-- Паузы после неудачного входа (Андрей 10.12.2026): растущая пауза для адреса компьютера,
-- с которого ошибаются (ключ «addr:…»), и мягкое замедление логина при ошибках с разных адресов
-- (ключ «login:…»). Логин не блокируется: чужую учётку так не запереть.
CREATE TABLE login_throttle (
    key           varchar(200) PRIMARY KEY,
    failures      integer NOT NULL,
    last_failure  timestamptz NOT NULL,
    next_allowed  timestamptz NOT NULL
);
