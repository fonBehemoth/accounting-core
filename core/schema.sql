-- Схема прототипа ядра. Все таблицы создаются заново функцией core.db.create_schema().

-- Справочник «Товары»
CREATE TABLE catalog_product (
    id          bigserial PRIMARY KEY,
    code        varchar(20)  NOT NULL UNIQUE,
    name        varchar(150) NOT NULL,
    deletion_mark boolean NOT NULL DEFAULT false
);

-- Справочник «Склады»
CREATE TABLE catalog_warehouse (
    id          bigserial PRIMARY KEY,
    code        varchar(20)  NOT NULL UNIQUE,
    name        varchar(150) NOT NULL,
    deletion_mark boolean NOT NULL DEFAULT false
);

-- Общая последовательность номеров документов всех видов.
-- Нужна, чтобы «момент времени» (дата + документ) однозначно упорядочивал
-- документы разных видов с одинаковой датой.
CREATE SEQUENCE document_id_seq;

-- Документы. Шапка общая для приходов и расходов, вид хранится в doc_type.
CREATE TABLE document (
    id          bigint PRIMARY KEY DEFAULT nextval('document_id_seq'),
    doc_type    varchar(20) NOT NULL CHECK (doc_type IN ('receipt', 'issue')),
    number      varchar(20) NOT NULL,
    doc_date    timestamp   NOT NULL,
    warehouse_id bigint     NOT NULL REFERENCES catalog_warehouse(id),
    posted      boolean     NOT NULL DEFAULT false,
    UNIQUE (doc_type, number)
);

-- Табличная часть «Товары» документа.
CREATE TABLE document_line (
    document_id bigint  NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    line_no     integer NOT NULL,
    product_id  bigint  NOT NULL REFERENCES catalog_product(id),
    quantity    numeric(15,3) NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (document_id, line_no)
);

-- Регистр накопления «Остатки товаров», вид — остатки.
-- Измерения: склад, товар. Ресурс: количество.
-- Каждая строка — движение, принадлежит документу-регистратору.
CREATE TABLE reg_stock_movement (
    recorder_id  bigint    NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    line_no      integer   NOT NULL,
    period       timestamp NOT NULL,
    movement     varchar(7) NOT NULL CHECK (movement IN ('receipt', 'expense')),
    warehouse_id bigint    NOT NULL REFERENCES catalog_warehouse(id),
    product_id   bigint    NOT NULL REFERENCES catalog_product(id),
    quantity     numeric(15,3) NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (recorder_id, line_no)
);
CREATE INDEX reg_stock_movement_dims ON reg_stock_movement (warehouse_id, product_id, period, recorder_id);
CREATE INDEX reg_stock_movement_period ON reg_stock_movement (period);
