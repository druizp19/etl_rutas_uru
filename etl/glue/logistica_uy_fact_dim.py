"""
logistica_uy_fact_dim - Logística Uruguay (SIM): raw CSV.gz -> fact_/dim_ Iceberg en la BD logistica.

Origen: s3://datalake-humanova/raw/country/uy/logistica/{rutas,entregas,documentos}/year=AAAA/month=MM/*.csv.gz
        (lo publica cargar_logistica_uy.py desde MET; _control/.../manifest.json trae filas y SHA-256).
Destino: glue_catalog.logistica.{dim_*, fact_*}  (Iceberg, curated/country/uy/logistica/<tabla>)

Cada corrida lee TODO el raw (pocos MB) y sincroniza cada tabla con MERGE:
  - inserta lo nuevo, actualiza solo las filas cuyo contenido cambió (hash_fila),
  - borra lo que ya no existe en origen.
Es idempotente: se puede re-ejecutar las veces que haga falta.
Tablas copy-on-write (sin archivos de borrado) para que Redshift Spectrum las lea sin problemas.

Parámetros opcionales (--clave valor): bucket, prefijo_raw, database, ubicacion, prefijo_logs,
validar_manifiestos (true/false), dias_snapshots.
"""
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone

import boto3
from awsglue.context import GlueContext
from awsglue.job import Job
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

args = getResolvedOptions(sys.argv, ["JOB_NAME"])
sc = SparkContext.getOrCreate()
glueContext = GlueContext(sc)
spark = glueContext.spark_session
job = Job(glueContext)
job.init(args["JOB_NAME"], args)
spark.conf.set("spark.sql.shuffle.partitions", "8")
spark.conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")
# Fechas de SIM = hora local de Montevideo: se guardan como timestamp SIN zona (timestamp_ntz).
spark.conf.set("spark.sql.session.timeZone", "UTC")

P = {
    "bucket": "datalake-humanova",
    "prefijo_raw": "raw/country/uy/logistica/",
    "database": "logistica",
    "ubicacion": "s3://datalake-humanova/curated/country/uy/logistica/",
    "prefijo_logs": "audit/etl_runs/country/uy/logistica/",
    "validar_manifiestos": "true",
    "dias_snapshots": "7",
}
presentes = [k for k in P if f"--{k}" in sys.argv]
if presentes:
    P.update(getResolvedOptions(sys.argv, presentes))

CAT = "glue_catalog"
DB = f"{CAT}.{P['database']}"
BUCKET = P["bucket"]
RAW = f"s3://{BUCKET}/{P['prefijo_raw']}"
RUN_ID = f"run-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
s3 = boto3.client("s3")


def log(msg):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}", flush=True)


# ==========================================================================
# 1. Validación de manifiestos: el SHA-256 de cada archivo debe coincidir con su manifiesto.
#    Evita leer un mes a medio publicar (S3 publica los objetos uno por uno).
# ==========================================================================
def validar_manifiestos():
    pag = s3.get_paginator("list_objects_v2")
    manifiestos = [o["Key"] for p in pag.paginate(Bucket=BUCKET, Prefix=P["prefijo_raw"] + "_control/")
                   for o in p.get("Contents", []) if o["Key"].endswith("manifest.json")]
    errores = []
    for key in manifiestos:
        man = json.loads(s3.get_object(Bucket=BUCKET, Key=key)["Body"].read())
        for a in man["archivos"]:
            meta = s3.head_object(Bucket=BUCKET, Key=a["key"]).get("Metadata", {})
            if meta.get("sha256") != a["sha256"]:
                errores.append(a["key"])
    if errores:
        raise RuntimeError(f"Archivos que no coinciden con su manifiesto (¿carga en curso?): {errores[:5]}")
    log(f"[1/4] {len(manifiestos)} manifiestos validados")
    return len(manifiestos)


# ==========================================================================
# 2. Lectura y limpieza del raw
# ==========================================================================
def leer(dataset: str) -> DataFrame:
    df = (spark.read.option("header", True).option("quote", '"').option("escape", '"')
          .option("mode", "FAILFAST").csv(f"{RAW}{dataset}/"))
    return df.withColumn("periodo", F.make_date(F.col("year").cast("int"), F.col("month").cast("int"), F.lit(1)))


def txt(c):
    """Texto limpio: sin espacios sobrantes; vacío -> NULL."""
    v = F.regexp_replace(F.trim(F.col(c)), r"\s+", " ")
    return F.when(v == "", None).otherwise(v)


def clave_texto(e):
    """Forma de comparación: mayúsculas y sin tildes ('Tacuarembó' = 'TACUAREMBO')."""
    return F.upper(F.translate(e, "ÁÉÍÓÚÜáéíóúü", "AEIOUUaeiouu"))


def norm(c):
    return clave_texto(txt(c))


def fecha(c):
    return F.to_date(txt(c), "dd-MM-yyyy")


def fecha_hora(c):
    return F.to_timestamp_ntz(txt(c), F.lit("dd-MM-yyyy HH:mm:ss"))


def fecha_y_hora(f, h):
    """Fecha + hora en columnas separadas. En rutas la fecha ya trae la hora: se acepta también."""
    return F.coalesce(F.to_timestamp_ntz(F.concat_ws(" ", txt(f), txt(h)), F.lit("dd-MM-yyyy HH:mm:ss")),
                      fecha_hora(f))


def entero(c):
    return txt(c).cast("int")


def decimal(c):
    return txt(c).cast("decimal(18,3)")


def sk(*cols):
    """Clave sustituta estable: md5 de los atributos normalizados. NULL si todos son NULL."""
    partes = [F.coalesce(norm(c), F.lit("")) for c in cols]
    return F.when(F.concat_ws("", *partes) == "", None).otherwise(F.md5(F.concat_ws("|", *partes)))


def auditoria(prefijo=""):
    return [
        txt(prefijo + "username_reg").alias("usuario_registro"),
        fecha_y_hora(prefijo + "fechareg", prefijo + "horareg").alias("fecha_hora_registro"),
        txt(prefijo + "username_mod").alias("usuario_modificacion"),
        fecha_y_hora(prefijo + "fechamod", prefijo + "horamod").alias("fecha_hora_modificacion"),
    ]


def ultimo_por(df, claves, orden):
    w = Window.partitionBy(*claves).orderBy(*orden)
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


rutas_raw = leer("rutas")
entregas_raw = leer("entregas")
docs_raw = leer("documentos")

# --- Documentos: un mismo documento puede venir en dos rutas (reprogramado): queda la ruta más reciente.
docs = ultimo_por(
    docs_raw.withColumn("_ruta", F.col("idrutacab").cast("bigint"))
            .withColumn("_mod", fecha_y_hora("fechamod", "horamod")),
    ["idguiaremisioncab"],
    [F.col("_ruta").desc(), F.col("_mod").desc_nulls_last(), F.col("nombreestado_seg").asc()],
).drop("_mod")
# --- Entregas: 41 filas repetidas idénticas en origen.
entregas = ultimo_por(entregas_raw.withColumn("_mod", fecha_y_hora("fechamod", "horamod")),
                      ["idrutadet"], [F.col("_mod").desc_nulls_last()]).drop("_mod")
rutas = rutas_raw

# ==========================================================================
# 3. Dimensiones
# ==========================================================================
def dim_por_nombre(fuentes, col_sk, col_nombre):
    """Una fila por nombre normalizado; se muestra la variante de escritura más frecuente."""
    u = None
    for df, c in fuentes:
        x = df.select(txt(c).alias("nombre")).filter("nombre IS NOT NULL")
        u = x if u is None else u.unionByName(x)
    u = u.withColumn("clave", clave_texto(F.col("nombre")))
    cuenta = u.groupBy("clave", "nombre").count()
    return (ultimo_por(cuenta, ["clave"], [F.col("count").desc(), F.col("nombre").asc()])
            .select(F.md5("clave").alias(col_sk), F.col("nombre").alias(col_nombre)))


dim_conductor = dim_por_nombre([(rutas, "nombreconductor"), (docs, "nombreconductor")],
                               "conductor_sk", "nombre_conductor")
dim_vehiculo = dim_por_nombre([(rutas, "numeroplaca")], "vehiculo_sk", "placa")
dim_centro = dim_por_nombre([(rutas, "nombrecentro")], "centro_sk", "nombre_centro")
dim_cliente = dim_por_nombre([(docs, "nombre_cliente"), (entregas, "razsocial")], "cliente_sk", "nombre_cliente")

dim_estado_entrega = (entregas
    .select(entero("idestadorutadet").alias("estado_entrega_id"), txt("nombreestado").alias("nombre_estado"),
            txt("colorestado").alias("color_estado"))
    .filter("estado_entrega_id IS NOT NULL")
    .groupBy("estado_entrega_id").agg(F.max("nombre_estado").alias("nombre_estado"),
                                      F.max("color_estado").alias("color_estado")))

ubic_e = entregas.select(txt("ubi_departamento").alias("d"), txt("ubi_distrito").alias("z"),
                         txt("ubi_lugar_entrega").alias("l"))
ubic_d = docs.select(txt("departamento").alias("d"), txt("distrito").alias("z"), txt("lugar_entrega").alias("l"))
ubic = ubic_e.unionByName(ubic_d).filter("coalesce(d, z, l) IS NOT NULL")
for c in ("d", "z", "l"):
    ubic = ubic.withColumn("k" + c, clave_texto(F.col(c)))


def canonico(c):
    """Un único valor por columna para cada forma normalizada: la escritura más frecuente, en mayúsculas.
    Así 'Las Piedras' y 'LAS PIEDRAS' quedan como un solo distrito al filtrar."""
    cuenta = ubic.filter(F.col(c).isNotNull()).groupBy("k" + c, c).count()
    return (ultimo_por(cuenta, ["k" + c], [F.col("count").desc(), F.col(c).desc()])
            .select("k" + c, F.upper(F.col(c)).alias(c + "_canon")))


dim_ubicacion = ubic.select("kd", "kz", "kl").distinct()
for c in ("d", "z", "l"):
    dim_ubicacion = dim_ubicacion.join(canonico(c), "k" + c, "left")
dim_ubicacion = dim_ubicacion.select(
    F.md5(F.concat_ws("|", *[F.coalesce(F.col("k" + c), F.lit("")) for c in ("d", "z", "l")])).alias("ubicacion_sk"),
    F.col("d_canon").alias("departamento"),
    F.col("z_canon").alias("distrito_zona"),
    F.col("l_canon").alias("direccion"))

# ==========================================================================
# 4. Hechos
# ==========================================================================
fact_ruta = (rutas.select(
    F.col("idrutacab").cast("bigint").alias("ruta_id"),
    sk("nombrecentro").alias("centro_sk"),
    sk("numeroplaca").alias("vehiculo_sk"),
    sk("nombreconductor").alias("conductor_sk"),
    txt("estado_ruta_guia").alias("estado_ruta"),
    fecha("fechaprogramacion").alias("fecha_programacion"),
    fecha_hora("fecha_despacho").alias("fecha_hora_despacho"),
    fecha_hora("fechainiruta").alias("fecha_hora_inicio_ruta"),
    fecha_hora("fechafinruta").alias("fecha_hora_fin_ruta"),
    entero("cant_guias").alias("cant_guias"),
    entero("cant_guias_entregadas").alias("cant_guias_entregadas"),
    entero("cant_guias_entregadas_parcial").alias("cant_guias_entrega_parcial"),
    entero("cant_guias_no_entregadas").alias("cant_guias_no_entregadas"),
    *auditoria(), F.col("periodo"))
    .withColumn("minutos_en_ruta",
                F.expr("CAST(timestampdiff(MINUTE, fecha_hora_inicio_ruta, fecha_hora_fin_ruta) AS INT)")))

# documento de cada entrega: mismo tipo, serie y número (si hubiera dos, el id más alto)
doc_clave = ultimo_por(
    docs.select(txt("nombre_tipo_entrega").alias("_t"), txt("serie_entrega").alias("_s"),
                txt("numero_entrega").alias("_n"), F.col("idguiaremisioncab").cast("bigint").alias("documento_id")),
    ["_t", "_s", "_n"], [F.col("documento_id").desc()])

fact_entrega = (entregas
    .join(doc_clave, (txt("tipo_guia") == F.col("_t")) & (txt("guia_serie") == F.col("_s"))
          & (txt("guia_numero") == F.col("_n")), "left")
    .select(
        F.col("idrutadet").cast("bigint").alias("entrega_id"),
        F.col("idrutacab").cast("bigint").alias("ruta_id"),
        F.col("documento_id"),
        entero("orden_grupo").alias("orden_en_ruta"),
        txt("tipo_guia").alias("tipo_documento"),
        txt("guia_serie").alias("serie"),
        txt("guia_numero").alias("numero"),
        txt("numeroguia").alias("numero_guia"),
        entero("idestadorutadet").alias("estado_entrega_id"),
        fecha_hora("fecha_entrega").alias("fecha_hora_entrega"),
        (entero("existe_foto") == 1).alias("tiene_foto"),
        decimal("peso").alias("peso"),
        entero("cnt_bultos").alias("bultos"),
        entero("cantidad_detalle").alias("cantidad_detalle"),
        sk("razsocial").alias("cliente_sk"),
        sk("ubi_departamento", "ubi_distrito", "ubi_lugar_entrega").alias("ubicacion_sk"),
        txt("numpedido").alias("numero_pedido"),
        txt("descripcion_obs").alias("observacion"),
        *auditoria(), F.col("periodo")))

flete = norm("flete")
fact_documento = (docs
    .join(dim_estado_entrega.select("estado_entrega_id", F.upper("nombre_estado").alias("_est")),
          norm("nombreestado_seg") == F.col("_est"), "left")
    .select(
        F.col("idguiaremisioncab").cast("bigint").alias("documento_id"),
        txt("nombre_tipo_entrega").alias("tipo_documento"),
        txt("serie_entrega").alias("serie"),
        txt("numero_entrega").alias("numero"),
        sk("nombre_cliente").alias("cliente_sk"),
        sk("departamento", "distrito", "lugar_entrega").alias("ubicacion_sk"),
        F.when(F.col("_ruta") > 0, F.col("_ruta")).alias("ruta_id"),
        sk("nombreconductor").alias("conductor_sk"),
        F.col("estado_entrega_id").alias("estado_seguimiento_id"),
        txt("nombreestado_seg").alias("estado_seguimiento"),
        fecha("fecha_entrega").alias("fecha_entrega"),
        txt("numpedido").alias("numero_pedido"),
        txt("oc_doc").alias("orden_compra"),
        decimal("peso").alias("peso"),
        entero("cantidad_bultos").alias("bultos"),
        F.when(flete.contains("LABORATORIO"), "PAGO POR LABORATORIO")
         .when(flete.contains("COBRAR"), "COBRAR EN DESTINO")
         .when(flete.isNotNull(), "OTRO").alias("flete"),
        txt("flete").alias("flete_detalle"),
        txt("dscalm").alias("almacen"),
        txt("dscfpago").alias("forma_pago"),
        txt("dscage").alias("agencia"),
        *auditoria(), F.col("periodo")))

# ==========================================================================
# 5. Escritura: MERGE en Iceberg (alta, cambio y baja), con hash de fila
# ==========================================================================
TABLAS = [
    ("dim_conductor", dim_conductor, ["conductor_sk"]),
    ("dim_vehiculo", dim_vehiculo, ["vehiculo_sk"]),
    ("dim_centro", dim_centro, ["centro_sk"]),
    ("dim_cliente", dim_cliente, ["cliente_sk"]),
    ("dim_ubicacion", dim_ubicacion, ["ubicacion_sk"]),
    ("dim_estado_entrega", dim_estado_entrega, ["estado_entrega_id"]),
    ("fact_ruta", fact_ruta, ["ruta_id"]),
    ("fact_entrega", fact_entrega, ["entrega_id"]),
    ("fact_documento", fact_documento, ["documento_id"]),
]
PROPIEDADES = ("'format-version'='2', 'write.format.default'='parquet', "
               "'write.parquet.compression-codec'='snappy', 'write.delete.mode'='copy-on-write', "
               "'write.update.mode'='copy-on-write', 'write.merge.mode'='copy-on-write'")


def sincronizar(nombre, df, claves):
    tabla = f"{DB}.{nombre}"
    columnas = [c for c in df.columns]
    df = (df.withColumn("hash_fila", F.md5(F.to_json(F.struct(*columnas))))
            .withColumn("fecha_carga", F.current_timestamp()))
    duplicadas = df.groupBy(*claves).count().filter("count > 1").count()
    if duplicadas:
        raise RuntimeError(f"{nombre}: {duplicadas} claves repetidas, no se escribe")
    vista = f"v_{nombre}"
    df.createOrReplaceTempView(vista)
    spark.sql(f"CREATE TABLE IF NOT EXISTS {tabla} USING iceberg "
              f"LOCATION '{P['ubicacion']}{nombre}' TBLPROPERTIES ({PROPIEDADES}) "
              f"AS SELECT * FROM {vista} WHERE 1 = 0")
    on = " AND ".join(f"t.{c} = s.{c}" for c in claves)
    spark.sql(f"""
        MERGE INTO {tabla} t USING {vista} s ON {on}
        WHEN MATCHED AND t.hash_fila <> s.hash_fila THEN UPDATE SET *
        WHEN NOT MATCHED THEN INSERT *
        WHEN NOT MATCHED BY SOURCE THEN DELETE
    """)
    filas = spark.table(tabla).count()
    log(f"   {nombre}: {filas} filas")
    limite = (datetime.now(timezone.utc) - timedelta(days=int(P["dias_snapshots"]))).strftime("%Y-%m-%d %H:%M:%S")
    spark.sql(f"CALL {CAT}.system.expire_snapshots(table => '{P['database']}.{nombre}', "
              f"older_than => TIMESTAMP '{limite}', retain_last => 5)")
    return filas


n_manifiestos = validar_manifiestos() if P["validar_manifiestos"].lower() == "true" else None
spark.sql(f"CREATE DATABASE IF NOT EXISTS {DB}")
log("[2/4] Raw leído: rutas %s, entregas %s, documentos %s" % (
    rutas_raw.count(), entregas_raw.count(), docs_raw.count()))
log("[3/4] Sincronizando tablas")
resumen = {nombre: sincronizar(nombre, df, claves) for nombre, df, claves in TABLAS}

# Controles: toda fact debe encontrar sus dimensiones
controles = {
    "entregas_sin_documento": spark.table(f"{DB}.fact_entrega").filter("documento_id IS NULL").count(),
    "entregas_sin_ruta": spark.sql(f"SELECT count(*) FROM {DB}.fact_entrega e LEFT ANTI JOIN {DB}.fact_ruta r "
                                   f"ON e.ruta_id = r.ruta_id").first()[0],
    "documentos_sin_cliente": spark.sql(f"SELECT count(*) FROM {DB}.fact_documento f LEFT ANTI JOIN "
                                        f"{DB}.dim_cliente d ON f.cliente_sk = d.cliente_sk "
                                        f"WHERE f.cliente_sk IS NOT NULL").first()[0],
}
log(f"[4/4] Controles: {controles}")

s3.put_object(
    Bucket=BUCKET, Key=f"{P['prefijo_logs']}{RUN_ID}.json", ContentType="application/json",
    Body=json.dumps({"runId": RUN_ID, "manifiestos": n_manifiestos, "tablas": resumen,
                     "controles": controles, "fin": datetime.now(timezone.utc).isoformat()},
                    ensure_ascii=False, indent=2).encode("utf-8"))
log(f"[FIN] {RUN_ID}")
job.commit()
