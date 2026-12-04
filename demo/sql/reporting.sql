-- Vistas de reporte de la demo del Inc. 1 (issue #71), SOLO en la base oip_demo.
--
-- - Esquema reporting: lo único que ve Metabase (DEC-180, insumo P-08). Las vistas son del
--   dueño (oip) y el rol oip_demo_lector solo tiene SELECT sobre ellas: no lee las tablas.
-- - Etiquetas en español solo aquí (DEC-199); los códigos de la base no cambian.
-- - Los montos ya vienen redondeados por el motor (DEC-060); aquí solo se formatea para leer:
--   porcentajes y precios de conversión con round(), que es presentación y no entra en ningún
--   cálculo.
-- - No toca las tablas de OIP ni sus migraciones: se borra entero con DROP SCHEMA.
--
-- Lo corre demo/inc1.sh lector como oip:  psql -U oip -d oip_demo -f reporting.sql
\set ON_ERROR_STOP on

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'oip_demo_lector') THEN
        CREATE ROLE oip_demo_lector NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5;
    END IF;
END
$$;
ALTER ROLE oip_demo_lector SET default_transaction_read_only = on;
ALTER ROLE oip_demo_lector SET statement_timeout = '30s';

DROP SCHEMA IF EXISTS reporting CASCADE;
CREATE SCHEMA reporting AUTHORIZATION oip;

-- --- Etiquetas -----------------------------------------------------------------------

CREATE FUNCTION reporting.usd(monto numeric) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN monto < 0 THEN '−$' || to_char(abs(monto), 'FM999,999,990.00')
                ELSE '$' || to_char(monto, 'FM999,999,990.00') END
$$;

CREATE FUNCTION reporting.comercio(codigo text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE codigo
        WHEN 'homedepot' THEN 'Home Depot'
        WHEN 'walmart' THEN 'Walmart'
        WHEN 'target' THEN 'Target'
        WHEN 'bestbuy' THEN 'Best Buy'
        WHEN 'gamestop' THEN 'GameStop'
        WHEN 'nintendo' THEN 'Nintendo Store'
        WHEN 'amazon' THEN 'Amazon'
        WHEN 'particular' THEN 'Particular'
        ELSE codigo END
$$;

CREATE FUNCTION reporting.resultado(codigo text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE codigo
        WHEN 'NIVEL_ASIGNADO' THEN 'Oportunidad'
        WHEN 'SIN_NIVEL' THEN 'Sin nivel'
        WHEN 'REVISION_MANUAL' THEN 'Revisión manual'
        WHEN 'SOLO_REFERENCIA' THEN 'Solo referencia'
        WHEN 'DESCARTADA' THEN 'Descartada'
        WHEN 'RECHAZADA_VALIDACION' THEN 'Rechazada (datos inválidos)'
        ELSE codigo END
$$;

CREATE FUNCTION reporting.nivel(codigo text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE codigo
        WHEN 'COMPRAR_YA' THEN 'Comprar ya'
        WHEN 'MUY_RECOMENDABLE' THEN 'Muy recomendable'
        WHEN 'RECOMENDABLE' THEN 'Recomendable'
        WHEN 'VIGILAR' THEN 'Vigilar'
        ELSE codigo END
$$;

CREATE FUNCTION reporting.canal(codigo text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE codigo WHEN 'amazon' THEN 'Amazon' WHEN 'local' THEN 'Venta local'
        ELSE codigo END
$$;

-- "MERCADO YA BARATO" -> "Mercado ya barato" (con Amazon en mayúscula).
CREATE FUNCTION reporting.motivo(codigo text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT replace(upper(left(codigo, 1)) || lower(substr(codigo, 2)), 'amazon', 'Amazon')
$$;

CREATE FUNCTION reporting.motivos(codigos text[]) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT string_agg(reporting.motivo(m), ' · ' ORDER BY n)
    FROM unnest(codigos) WITH ORDINALITY AS t(m, n)
$$;

CREATE FUNCTION reporting.causas(codigos text[]) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT replace(lower(reporting.motivos(codigos)), 'amazon', 'Amazon')
$$;

-- Estado de un canal en una frase: "Disponible · margen neto $61.44 · Comprar ya",
-- "Cerrado: demanda local baja" o "Por revisar: sin referencia de usados".
CREATE FUNCTION reporting.estado_canal(
    estado text, cerrado text[], por_revisar text[], margen numeric, nivel text
) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE estado
        WHEN 'DISPONIBLE' THEN 'Disponible'
            || coalesce(' · margen neto ' || reporting.usd(margen), '')
            || coalesce(' · ' || reporting.nivel(nivel), '')
        WHEN 'CERRADO' THEN 'Cerrado: ' || reporting.causas(cerrado)
        WHEN 'POR_REVISAR' THEN 'Por revisar: ' || reporting.causas(por_revisar)
        ELSE estado END
$$;

-- --- Vistas --------------------------------------------------------------------------

-- La oferta evaluada (TAB-05): título y precios de su observación.
CREATE VIEW reporting.oferta AS
SELECT DISTINCT ON (p.observation_id)
       p.observation_id, p.title, p.price, p.was_price, p.observed_at
FROM price_observation AS p
ORDER BY p.observation_id, p.observed_at;

CREATE VIEW reporting.embudo AS
WITH carga AS (
    SELECT coalesce(sum(loaded), 0) AS cargados, coalesce(sum(rejected), 0) AS rechazados
    FROM load_run
), evaluadas AS (
    SELECT count(*) AS n FROM evaluation
    WHERE result <> 'RECHAZADA_VALIDACION' AND previous_evaluation_id IS NULL
), oportunidades AS (
    SELECT count(*) AS n FROM open_opportunity
)
SELECT 1 AS "Orden", 'Registros cargados' AS "Paso", cargados AS "Cantidad" FROM carga
UNION ALL SELECT 2, 'Renglones rechazados en la carga', rechazados FROM carga
UNION ALL SELECT 3, 'Ofertas evaluadas por el motor', n FROM evaluadas
UNION ALL SELECT 4, 'Oportunidades abiertas', n FROM oportunidades;

CREATE VIEW reporting.oportunidades AS
SELECT
    o.title AS "Producto",
    reporting.comercio(l.retailer_code) AS "Comercio",
    o.price AS "Precio de compra (USD)",
    o.was_price AS "Precio 'antes' anunciado (USD)",
    round(e.real_discount, 1) AS "Descuento real (%)",
    e.purchase_cost AS "Costo de compra (USD)",
    reporting.canal(e.chosen_channel) AS "Canal elegido",
    round(c.sale_price, 2) AS "Precio de venta (USD)",
    c.net_margin AS "Margen neto (USD)",
    round(c.net_margin_pct, 1) AS "Margen neto (%)",
    c.units AS "Unidades sugeridas",
    reporting.nivel(e.alert_level) AS "Nivel",
    format(
        'Precio habitual %s y hoy %s: %s%% abajo de verdad. Vendiendo en %s a %s deja %s'
        || ' netos por unidad.',
        reporting.usd(round((e."references" ->> 'precio_habitual')::numeric, 2)),
        reporting.usd(o.price),
        round(e.real_discount, 1),
        reporting.canal(e.chosen_channel),
        reporting.usd(round(c.sale_price, 2)),
        reporting.usd(c.net_margin)
    ) AS "Por qué",
    e.evaluated_at AS "Evaluada"
FROM open_opportunity AS e
JOIN listing AS l ON l.id = e.listing_id
LEFT JOIN reporting.oferta AS o ON o.observation_id = e.offer_observation_id
LEFT JOIN evaluation_channel AS c ON c.evaluation_id = e.id AND c.channel = e.chosen_channel;

CREATE VIEW reporting.evaluaciones AS
SELECT
    coalesce(o.title, '(renglón rechazado: no se guarda su contenido)') AS "Producto",
    reporting.comercio(l.retailer_code) AS "Comercio",
    o.price AS "Precio (USD)",
    reporting.resultado(e.result) AS "Resultado",
    reporting.nivel(e.alert_level) AS "Nivel",
    -- Canal elegido solo con NIVEL_ASIGNADO o SIN_NIVEL (DEC-306): una fila guardada antes de
    -- T31 con canal en otro resultado se muestra nula, como la lee el Core (CTR-06, DEC-319).
    reporting.canal(CASE WHEN e.result IN ('NIVEL_ASIGNADO','SIN_NIVEL') THEN e.chosen_channel END)
        AS "Canal elegido",
    coalesce(reporting.motivo(e.main_reason), reporting.motivo(e.rejection_reason),
             CASE WHEN e.result = 'NIVEL_ASIGNADO' THEN 'Ninguno: pasa todas las reglas' END)
        AS "Motivo principal",
    coalesce(reporting.motivos(e.reasons), reporting.motivo(e.rejection_reason),
             CASE WHEN e.result = 'NIVEL_ASIGNADO' THEN 'Ninguno' END)
        AS "Todos los motivos",
    round(e.real_discount, 1) AS "Descuento real (%)",
    reporting.estado_canal(a.state, a.closed_causes, a.review_causes, a.net_margin, a.level)
        AS "Amazon",
    reporting.estado_canal(v.state, v.closed_causes, v.review_causes, v.net_margin, v.level)
        AS "Venta local",
    e.evaluated_at AS "Evaluada"
FROM evaluation AS e
LEFT JOIN listing AS l ON l.id = e.listing_id
LEFT JOIN reporting.oferta AS o ON o.observation_id = e.offer_observation_id
LEFT JOIN evaluation_channel AS a ON a.evaluation_id = e.id AND a.channel = 'amazon'
LEFT JOIN evaluation_channel AS v ON v.evaluation_id = e.id AND v.channel = 'local';

CREATE VIEW reporting.rechazos_de_carga AS
SELECT
    lr.file_name AS "Archivo",
    r.line_number AS "Renglón",
    CASE r.record_type
        WHEN 'observation' THEN 'Observación de precio'
        WHEN 'local_comparable' THEN 'Comparable local'
        WHEN 'local_estimate' THEN 'Estimado local'
        WHEN 'msrp' THEN 'Precio de lista (MSRP)'
        WHEN 'local_demand' THEN 'Demanda local'
        WHEN 'store_visit' THEN 'Visita a tienda'
        WHEN 'actual_result' THEN 'Resultado real'
        WHEN 'client_request' THEN 'Solicitud de cliente'
        ELSE '(sin tipo reconocible)' END AS "Tipo de registro",
    reporting.motivo(r.reason) AS "Motivo",
    CASE
        WHEN r.reason LIKE 'TIPO DE REGISTRO DESCONOCIDO%'
            THEN 'El renglón no es de ningún tipo que OIP conozca'
        WHEN r.reason LIKE 'CAMPO OBLIGATORIO FALTANTE%'
            THEN 'Falta un dato obligatorio o su valor no es válido'
        WHEN r.reason LIKE 'PRECIO INV%'
            THEN 'El precio es cero, negativo o no es un número'
        WHEN r.reason LIKE 'DOMINIO NO AUTORIZADO%'
            THEN 'El enlace no es de un sitio autorizado para ese comercio'
        WHEN r.reason LIKE 'CIUDAD NO CONFIGURADA%'
            THEN 'La ciudad no está dada de alta'
        ELSE '' END AS "Qué significa",
    lr.started_at AS "Cargado"
FROM load_rejection AS r
JOIN load_run AS lr ON lr.id = r.load_run_id;

-- --- Permisos: solo lectura y solo sobre reporting -----------------------------------
-- Todo rol hereda lo de PUBLIC: aquí se le quita a PUBLIC en oip_demo (conectarse, tablas
-- temporales, el esquema public y las funciones de reporting) y se da solo al lector. Sin
-- TEMP ni CREATE en ningún esquema, el lector no puede escribir aunque apague
-- default_transaction_read_only. La base oip NO se toca (pendiente en la nota del Inc. 1).

REVOKE CONNECT, TEMPORARY ON DATABASE oip_demo FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA reporting FROM PUBLIC;
GRANT CONNECT ON DATABASE oip_demo TO oip_demo_lector;
GRANT USAGE ON SCHEMA reporting TO oip_demo_lector;
GRANT SELECT ON ALL TABLES IN SCHEMA reporting TO oip_demo_lector;
-- Las vistas llaman a estas funciones con los permisos de quien consulta.
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA reporting TO oip_demo_lector;

COMMIT;
