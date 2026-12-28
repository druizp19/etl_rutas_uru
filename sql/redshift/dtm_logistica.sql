-- dtm_logistica · Redshift Serverless (workgroup biperu)
-- Mismo patrón que dtm_finanzas: esquema externo con IAM_ROLE 'SESSION' sobre la BD logistica del
-- Glue Data Catalog (tablas Iceberg que carga el job logistica_uy_fact_dim) y vistas materializadas
-- en uru, refrescadas por uru.refrescar_logistica() (SECURITY DEFINER) desde el Step Function.
--
-- 1) Ejecutar en la base dev:
--      CREATE DATABASE dtm_logistica;
-- 2) El resto, conectado a dtm_logistica:

CREATE EXTERNAL SCHEMA IF NOT EXISTS ext_logistica
FROM DATA CATALOG DATABASE 'logistica'
IAM_ROLE 'SESSION'
CATALOG_ID '743179928697';

CREATE SCHEMA IF NOT EXISTS uru;

CREATE MATERIALIZED VIEW uru.dim_centro AS
SELECT centro_sk,
       nombre_centro,
       fecha_carga
FROM ext_logistica.dim_centro;

CREATE MATERIALIZED VIEW uru.dim_cliente AS
SELECT cliente_sk,
       nombre_cliente,
       fecha_carga
FROM ext_logistica.dim_cliente;

CREATE MATERIALIZED VIEW uru.dim_conductor AS
SELECT conductor_sk,
       nombre_conductor,
       fecha_carga
FROM ext_logistica.dim_conductor;

CREATE MATERIALIZED VIEW uru.dim_estado_entrega AS
SELECT estado_entrega_id,
       nombre_estado,
       color_estado,
       fecha_carga
FROM ext_logistica.dim_estado_entrega;

CREATE MATERIALIZED VIEW uru.dim_ubicacion AS
SELECT ubicacion_sk,
       departamento,
       distrito_zona,
       direccion,
       fecha_carga
FROM ext_logistica.dim_ubicacion;

CREATE MATERIALIZED VIEW uru.dim_vehiculo AS
SELECT vehiculo_sk,
       placa,
       fecha_carga
FROM ext_logistica.dim_vehiculo;

CREATE MATERIALIZED VIEW uru.fact_ruta AS
SELECT ruta_id,
       centro_sk,
       vehiculo_sk,
       conductor_sk,
       estado_ruta,
       fecha_programacion,
       fecha_hora_despacho,
       fecha_hora_inicio_ruta,
       fecha_hora_fin_ruta,
       cant_guias,
       cant_guias_entregadas,
       cant_guias_entrega_parcial,
       cant_guias_no_entregadas,
       usuario_registro,
       fecha_hora_registro,
       usuario_modificacion,
       fecha_hora_modificacion,
       periodo,
       minutos_en_ruta,
       fecha_carga
FROM ext_logistica.fact_ruta;

CREATE MATERIALIZED VIEW uru.fact_entrega AS
SELECT entrega_id,
       ruta_id,
       documento_id,
       orden_en_ruta,
       tipo_documento,
       serie,
       numero,
       numero_guia,
       estado_entrega_id,
       fecha_hora_entrega,
       tiene_foto,
       peso,
       bultos,
       cantidad_detalle,
       cliente_sk,
       ubicacion_sk,
       numero_pedido,
       observacion,
       usuario_registro,
       fecha_hora_registro,
       usuario_modificacion,
       fecha_hora_modificacion,
       periodo,
       fecha_carga
FROM ext_logistica.fact_entrega;

CREATE MATERIALIZED VIEW uru.fact_documento AS
SELECT documento_id,
       tipo_documento,
       serie,
       numero,
       cliente_sk,
       ubicacion_sk,
       ruta_id,
       conductor_sk,
       estado_seguimiento_id,
       estado_seguimiento,
       fecha_entrega,
       numero_pedido,
       orden_compra,
       peso,
       bultos,
       flete,
       flete_detalle,
       almacen,
       forma_pago,
       agencia,
       usuario_registro,
       fecha_hora_registro,
       usuario_modificacion,
       fecha_hora_modificacion,
       periodo,
       fecha_carga
FROM ext_logistica.fact_documento;

-- Refresco de todas las vistas. SECURITY DEFINER: corre con los permisos del dueño de las vistas,
-- así el Step Function (rol-step-function) puede refrescarlas sin ser su dueño.
CREATE OR REPLACE PROCEDURE uru.refrescar_logistica()
AS $$
BEGIN
    REFRESH MATERIALIZED VIEW uru.dim_centro;
    REFRESH MATERIALIZED VIEW uru.dim_cliente;
    REFRESH MATERIALIZED VIEW uru.dim_conductor;
    REFRESH MATERIALIZED VIEW uru.dim_estado_entrega;
    REFRESH MATERIALIZED VIEW uru.dim_ubicacion;
    REFRESH MATERIALIZED VIEW uru.dim_vehiculo;
    REFRESH MATERIALIZED VIEW uru.fact_ruta;
    REFRESH MATERIALIZED VIEW uru.fact_entrega;
    REFRESH MATERIALIZED VIEW uru.fact_documento;
END;
$$ LANGUAGE plpgsql
SECURITY DEFINER;

-- Permisos (mismo esquema que dtm_finanzas)
GRANT USAGE ON SCHEMA uru TO "IAMR:rol-step-function";
GRANT SELECT ON ALL TABLES IN SCHEMA uru TO "IAMR:rol-step-function";
GRANT EXECUTE ON PROCEDURE uru.refrescar_logistica() TO "IAMR:rol-step-function";
