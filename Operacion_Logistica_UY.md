# Logística Uruguay (SIM) · de SQL Server a Athena y Redshift

Documentación completa del proceso. Estado al 17 de diciembre de 2026.

## 1. Resumen

Los datos de seguimiento de transporte de SIM Uruguay (rutas, entregas y documentos) se extraen cada hora desde SQL Server, se guardan sin transformar en el data lake (S3), se modelan como tablas **fact** y **dim** consultables en **Athena** y se publican como vistas materializadas en **Redshift**. Todo corre solo cada hora, sin intervención manual.

| Capa | Dónde | Qué hay |
| --- | --- | --- |
| Origen | SQL Server MET → servidor vinculado `[10.101.3.180].[sim]` | `BI.usp_seguimiento_transporte`, modos 1, 2 y 3 |
| Extracción | Servidor MET (EC2AMAZ-LE8JDMA), Programador de tareas de Windows | Programa Python `cargar_logistica_uy.py` |
| Raw | `s3://datalake-humanova/raw/country/uy/logistica/` | CSV.gz por mes + manifiesto con SHA-256 |
| Curated | Glue Data Catalog, BD `logistica` · `s3://datalake-humanova/curated/country/uy/logistica/` | 3 fact + 6 dim en Iceberg (Athena) |
| Datamart | Redshift Serverless `biperu`, base `dtm_logistica` | Esquema externo `ext_logistica` y vistas materializadas en `uru` |

## 2. Arquitectura y flujo por hora

```
Cada hora en punto (servidor MET)
  Programador de tareas: UY_Logistica_SIM_Raw_S3_Diario
    └─ cargar_logistica_uy.py incremental
         ├─ EXEC usp_seguimiento_transporte (modos 1, 2, 3) por mes
         └─ sube a S3 raw: rutas / entregas / documentos .csv.gz  →  _control/.../manifest.json (al final)

S3 "Object Created" manifest.json
  └─ EventBridge  logistica-uy-s3
       └─ Lambda  logistica-uy-dispatch   (una sola carga aunque lleguen dos manifiestos)
            └─ Step Function  logistica-uy
                 1. Espera 10 minutos
                 2. Glue logistica_uy_fact_dim  → MERGE en las tablas Iceberg de la BD logistica
                 3. Redshift: CALL uru.refrescar_logistica()  → refresca las 9 vistas materializadas
```

Tiempos aproximados: extracción de 1 a 3 minutos, espera de 10 minutos, Glue de 4 minutos y refresco de Redshift en segundos. Los datos quedan disponibles en Redshift unos 20 minutos después de cada hora en punto. Power BI los muestra cuando se actualiza su modelo.

## 3. Componentes y ubicación

| Componente | Nombre / ruta | Fuente en este repositorio |
| --- | --- | --- |
| Programa de extracción | `C:\Users\Administrator\Desktop\etl_rutas_uru\cargar_logistica_uy.py` (MET) | `cargar_logistica_uy.py`, `logistica_uy/` |
| Intérprete | `C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe` (no usar el alias de WindowsApps) | `requirements.txt` |
| Tarea programada | `UY_Logistica_SIM_Raw_S3_Diario`, cada hora en punto, como Administrator | `registrar_tarea.ps1` |
| Configuración | `.env` junto al programa (no se versiona) | `.env.example` |
| Raw | `s3://datalake-humanova/raw/country/uy/logistica/` | — |
| Job Glue | `logistica_uy_fact_dim` (Glue 5.0, 2 × G.1X, rol `BIGlueDataLakeRole`) | `etl/glue/logistica_uy_fact_dim.py`, `.job.json` |
| Script del job en S3 | `s3://datalake-humanova/libs/logistica/glue/logistica_uy_fact_dim.py` | — |
| Tablas fact/dim | Glue Data Catalog `logistica.*` (Iceberg) | — |
| Resumen de cada ETL | `s3://datalake-humanova/audit/etl_runs/country/uy/logistica/run-*.json` | — |
| Redshift | workgroup `biperu`, base `dtm_logistica`, esquemas `ext_logistica` y `uru` | `sql/redshift/dtm_logistica.sql` |
| Automatización | Stack CloudFormation `logistica-uy-automatizacion` (Step Function `logistica-uy`, Lambda `logistica-uy-dispatch`, regla `logistica-uy-s3`) | `infra/logistica_uy_automatizacion.yaml` |
| Respaldo del paso de SQL Agent | — | `respaldo_msdb/` |

## 4. Extracción (servidor MET)

### 4.1 Qué consulta

`EXEC [10.101.3.180].[sim].[BI].[usp_seguimiento_transporte] <modo>, '1', '', '<desde dd-MM-yyyy>', '<hasta dd-MM-yyyy>'`

| Modo | Conjunto | Grano |
| --- | --- | --- |
| 1 | rutas | una ruta de reparto |
| 2 | entregas | una guía dentro de una ruta |
| 3 | documentos | un documento emitido (factura o remito) |

Lee en bloques de 1.000 filas y extrae los tres modos a un directorio temporal antes de subir nada, para que un fallo de SQL no deje un mes a medio publicar.

### 4.2 Ventanas mensuales

| Modo del programa | Meses | Cuándo |
| --- | --- | --- |
| `historico` | enero 2021 a noviembre 2026 (71 meses) | Una vez, a mano. Ya ejecutado |
| `incremental` | diciembre 2026 en adelante | Cada hora (tarea programada) |

- Cada ejecución lee el mes en curso **desde el día 1 hasta la fecha de hoy** (fecha de Montevideo) y reemplaza sus archivos. El corte es por día, no por hora.
- Durante los primeros 7 días de un mes se relee también el mes anterior completo, por si SIM lo corrige. El día 8 se hace la lectura final y el mes queda cerrado con una marca `AAAA-MM.ok`.
- Si el servidor estuvo apagado, en la siguiente ejecución recupera los meses pendientes.

### 4.3 Código (arquitectura hexagonal)

```
cargar_logistica_uy.py            punto de entrada (mismos argumentos de siempre)
logistica_uy/
  domain/model.py                 reglas puras: meses, relectura de 7 días, manifiesto
  application/ports.py            puertos: FuenteLogistica, SerializadorArchivo, AlmacenObjetos,
                                  RegistroCheckpoints, Reloj
  application/cargar_logistica.py caso de uso CargarLogistica
  adapters/outbound/sql_server.py SQL Server (pyodbc)
  adapters/outbound/csv_gzip.py   CSV UTF-8 gzip determinista + SHA-256
  adapters/outbound/s3.py         S3 (boto3), valida que la identidad sea s3-uploader
  adapters/outbound/local.py      checkpoints en disco y reloj
  adapters/inbound/cli.py         CLI, logs, reintentos y composición de dependencias
  config.py                       variables LOGISTICA_* del entorno o del .env
tests/test_logistica.py           7 pruebas con dobles (sin SQL ni AWS)
```

Comandos (en MET, PowerShell):

```powershell
& "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe" "C:\Users\Administrator\Desktop\etl_rutas_uru\cargar_logistica_uy.py" incremental --probar-conexion
```
```powershell
& "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe" "C:\Users\Administrator\Desktop\etl_rutas_uru\cargar_logistica_uy.py" incremental
```
```powershell
python -m unittest discover -s tests -v
```

### 4.4 Configuración (`.env`)

Prioridad: variable de entorno real > `.env` > valor por defecto. Plantilla completa en `.env.example`. Ninguna credencial vive en el código.

| Variable | Por defecto | Uso |
| --- | --- | --- |
| `LOGISTICA_SQL_SERVER` / `LOGISTICA_SQL_DATABASE` | `SRV01SQLBIPE` / `master` | Servidor SQL |
| `LOGISTICA_SQL_USER` / `LOGISTICA_SQL_PASSWORD` | vacío | Vacío = autenticación de Windows; con valor = autenticación SQL |
| `LOGISTICA_SQL_DRIVER` | autodetecta 18 o 17 | Driver ODBC |
| `LOGISTICA_SQL_ENCRYPT` / `LOGISTICA_SQL_TRUST_SERVER_CERTIFICATE` | `yes` / `no` | Cifrado; el Driver 18 valida el certificado |
| `LOGISTICA_SQL_CONNECTION` | vacío | Cadena ODBC completa (ignora lo anterior) |
| `LOGISTICA_AWS_PROFILE` | `s3-uploader` si existe | Perfil de `~/.aws/credentials` |
| `LOGISTICA_AWS_EXPECTED_USER` / `LOGISTICA_AWS_VERIFY_IDENTITY` | `s3-uploader` / `yes` | Rechaza cualquier otra identidad AWS |
| `LOGISTICA_S3_BUCKET` / `LOGISTICA_S3_PREFIX` | `datalake-humanova` / `raw/country/uy/logistica` | Destino |
| `LOGISTICA_STATE_DIR` | `%LOCALAPPDATA%\UY_Logistica_SIM_Raw_S3` | Carpeta de checkpoints |
| `LOGISTICA_LOG_DIR` | `logs\` junto al programa | Logs (uno por día, 60 días) |
| `LOGISTICA_REINTENTOS` / `LOGISTICA_ESPERA_REINTENTO_MIN` | `2` / `10` | Reintentos de la ejecución completa |

### 4.5 Programación (Programador de tareas)

- Se registra con `registrar_tarea.ps1` (PowerShell como administrador, en la carpeta del programa). Si se vuelve a ejecutar, **reemplaza** la tarea existente.
- Frecuencia: **cada 60 minutos, en punto, las 24 horas** (`-IntervaloMinutos`). Si una carga sigue en marcha, la siguiente se omite; una ejecución colgada se corta a los 55 minutos. El nombre `_Diario` se conserva para que al registrarla se reemplace la tarea anterior y no queden dos.
- Corre como Administrator aunque nadie haya iniciado sesión. Pide la contraseña de Windows de esa cuenta, que guarda Windows. Si la contraseña cambia, hay que volver a ejecutar el script.
- Si el servidor estuvo apagado a esa hora, corre al encenderse (`StartWhenAvailable`).
- Los reintentos los hace Python, porque el reinicio por fallo del Programador de tareas no reacciona al código de salida. Si fallan todos, la tarea muestra `LastTaskResult = 1`.

```powershell
powershell -ExecutionPolicy Bypass -File .\registrar_tarea.ps1
```
```powershell
Start-ScheduledTask -TaskName UY_Logistica_SIM_Raw_S3_Diario
```
```powershell
Get-ScheduledTask -TaskName UY_Logistica_SIM_Raw_S3_Diario | Get-ScheduledTaskInfo | Select-Object NextRunTime, LastRunTime, LastTaskResult
```

### 4.6 Por qué Programador de tareas y no SQL Server Agent

SQL Agent corre como `NT Service\SQLSERVERAGENT`, que no puede leer el Python ni la carpeta instalados en el perfil de Administrator y no tiene el perfil AWS `s3-uploader` (su identidad AWS es el rol de la instancia, `CLOUDWATCH_EC2_WINDOWS`). La tarea programada corre como Administrator, que ya tiene todo. Encadenar Programador de tareas → Python → job de Agent se descartó: `sp_start_job` no espera el resultado y habría dos lugares para revisar errores.

## 5. Capa raw en S3

```
raw/country/uy/logistica/
  rutas/year=AAAA/month=MM/rutas.csv.gz
  entregas/year=AAAA/month=MM/entregas.csv.gz
  documentos/year=AAAA/month=MM/documentos.csv.gz
  _control/year=AAAA/month=MM/manifest.json
```

- Año y mes son el intervalo consultado al procedimiento. Un mes sin datos tiene solo la cabecera.
- CSV UTF-8 con cabecera, comprimido con gzip (Athena lo lee directamente; gzip reduce el almacenamiento y lo que cobra Athena por consulta). Distingue NULL (vacío sin comillas) de texto vacío (`""`).
- El manifiesto se publica **al final**, con fechas desde y hasta, hora UTC y filas, columnas y SHA-256 de cada archivo. Cada archivo también lleva su SHA-256 en los metadatos de S3.
- Cada ejecución sobrescribe las mismas claves del mes. No se acumulan archivos por día.
- Escribe el usuario IAM `s3-uploader` (cuenta 743179928697), con `s3:PutObject` sobre este prefijo.

## 6. Modelo fact / dim

### 6.1 Criterio

Una **fact** registra hechos que ocurren y se cuentan o suman, y crece todos los días. Una **dim** describe el quién, qué o dónde de esos hechos; es pequeña y cambia poco. Los valores de pocas categorías que solo usa una fact (almacén, forma de pago, agencia, flete, estado de la ruta) quedan como columnas de esa fact y no como dimensión propia.

### 6.2 Relaciones

| Fact | Se une con |
| --- | --- |
| fact_ruta | dim_centro, dim_vehiculo, dim_conductor |
| fact_entrega | fact_ruta (`ruta_id`), fact_documento (`documento_id`), dim_cliente, dim_ubicacion, dim_estado_entrega |
| fact_documento | fact_ruta (`ruta_id`), dim_cliente, dim_ubicacion, dim_conductor, dim_estado_entrega (`estado_seguimiento_id`) |

### 6.3 Diccionario de datos

Todas las tablas tienen `fecha_carga` (instante UTC en que el ETL escribió o cambió la fila) y, solo en Athena, `hash_fila` (control interno del ETL).

**fact_ruta**: una fila por ruta. Clave `ruta_id`.

| Columna | Tipo | Descripción |
| --- | --- | --- |
| ruta_id | bigint | `idrutacab` de SIM |
| centro_sk, vehiculo_sk, conductor_sk | string | → dim_centro, dim_vehiculo, dim_conductor |
| estado_ruta | string | Finalizado, Confirmado, Despachado, De Baja, En Ruta |
| fecha_programacion | date | Fecha programada de la ruta |
| fecha_hora_despacho, fecha_hora_inicio_ruta, fecha_hora_fin_ruta | timestamp | Hora local de Montevideo |
| cant_guias, cant_guias_entregadas, cant_guias_entrega_parcial, cant_guias_no_entregadas | int | Contadores de SIM |
| minutos_en_ruta | int | fin − inicio (ver §11: poco confiable) |
| usuario_registro, fecha_hora_registro, usuario_modificacion, fecha_hora_modificacion | | Auditoría de SIM |
| periodo | date | Mes del archivo raw (primer día) |

**fact_entrega**: una fila por intento de entrega (guía dentro de una ruta). Clave `entrega_id`. Si un documento se reprograma, aparece en dos rutas con dos estados ("Reprogramado" y luego "Entregado").

| Columna | Tipo | Descripción |
| --- | --- | --- |
| entrega_id | bigint | `idrutadet` de SIM |
| ruta_id | bigint | → fact_ruta |
| documento_id | bigint | → fact_documento (por tipo + serie + número) |
| orden_en_ruta | int | Orden de visita |
| tipo_documento, serie, numero, numero_guia | string | E-FACTURA, E-REMITO, E-REMITO(DGI), REMITO DE SALIDA |
| estado_entrega_id | int | → dim_estado_entrega |
| fecha_hora_entrega | timestamp | Vacía si no se entregó |
| tiene_foto | boolean | Si hay foto de la entrega |
| peso | decimal(18,3) | |
| bultos, cantidad_detalle | int | |
| cliente_sk, ubicacion_sk | string | → dim_cliente, dim_ubicacion |
| numero_pedido, observacion | string | Observación: No recibido por Cliente, Devolución Autorizada, Faltante |
| auditoría y periodo | | Igual que en fact_ruta |

**fact_documento**: una fila por documento. Clave `documento_id`. Si salió en varias rutas, queda la más reciente; el historial de intentos está en fact_entrega.

| Columna | Tipo | Descripción |
| --- | --- | --- |
| documento_id | bigint | `idguiaremisioncab` de SIM |
| tipo_documento, serie, numero | string | |
| cliente_sk, ubicacion_sk, conductor_sk | string | → dimensiones |
| ruta_id | bigint | NULL si no salió en ninguna ruta (≈49 %, casi todos remitos internos a FARMACO URUGUAYO) |
| estado_seguimiento_id, estado_seguimiento | int, string | Estado actual (→ dim_estado_entrega) |
| fecha_entrega | date | |
| numero_pedido, orden_compra | string | |
| peso, bultos | decimal, int | |
| flete | string | Normalizado: PAGO POR LABORATORIO, COBRAR EN DESTINO, OTRO |
| flete_detalle | string | Texto original del flete |
| almacen, forma_pago, agencia | string | |
| auditoría y periodo | | Igual que en fact_ruta |

**Dimensiones**

| Tabla | Clave | Atributos | Filas |
| --- | --- | --- | --- |
| dim_conductor | conductor_sk | nombre_conductor | 14 |
| dim_vehiculo | vehiculo_sk | placa | 15 |
| dim_centro | centro_sk | nombre_centro | 3 |
| dim_cliente | cliente_sk | nombre_cliente | 497 |
| dim_ubicacion | ubicacion_sk | departamento, distrito_zona, direccion | 515 |
| dim_estado_entrega | estado_entrega_id | nombre_estado, color_estado | 8 |

En Montevideo, `distrito_zona` trae zonas de reparto (C1–C4, L1, L2); en el interior, la localidad.

### 6.4 Reglas de limpieza

- **Texto:** se quitan espacios sobrantes y el texto vacío pasa a NULL.
- **Claves de dimensión (`*_sk`):** md5 del texto en mayúsculas y sin tildes. "Tacuarembó" y "TACUAREMBO", o "Las Piedras" y "LAS PIEDRAS", son el mismo valor.
- **Valor mostrado:** para cada valor normalizado se muestra una sola escritura, la más frecuente. En ubicación va en mayúsculas, así un distrito aparece una sola vez al filtrar (104 → 86 distritos).
- **Fechas:** SIM las da como `dd-MM-yyyy` (y `HH:mm:ss`). Se guardan como `date` / `timestamp` **sin zona horaria**, en hora local de Montevideo. En rutas la fecha de registro ya trae la hora.
- **Duplicados:** en entregas hay 41 filas repetidas idénticas en origen y queda una. En documentos, un documento en dos rutas queda con la ruta más reciente.
- **Flete:** se unifican las variantes ("Flete pago por el laboratorio", "PAGO POR EL LABORATORIO", "AGO POR EL LABORATORIO"…).
- **Columnas descartadas:** `ubi_provincia` (siempre vacía), `nombreestado` de documentos (siempre "Activo"), `colorestado_entrega`.

## 7. ETL en Glue: `logistica_uy_fact_dim`

Mismo patrón que los jobs Iceberg existentes (`Iqvia_pmecu_*`, `finanzas_fact_cuentamayor`).

1. **Valida los manifiestos:** compara el SHA-256 de cada archivo con su manifiesto. Si alguno no coincide (carga en curso), falla sin escribir nada.
2. **Lee todo el raw** (pocos MB), directamente de los CSV.gz y sin tablas raw en el catálogo, y aplica la limpieza de §6.4.
3. **Sincroniza cada tabla con `MERGE`:** inserta lo nuevo, actualiza solo las filas cuyo contenido cambió (`hash_fila`) y borra lo que ya no existe en origen. Es **idempotente**: se puede ejecutar las veces que haga falta.
4. **Controles:** entregas sin documento, entregas sin ruta y documentos sin cliente (todos en 0). Antes de escribir, falla si alguna clave viene repetida.
5. **Mantenimiento:** borra snapshots Iceberg de más de 7 días (conserva los últimos 5).
6. **Resumen** en `audit/etl_runs/country/uy/logistica/run-*.json`.

Las tablas son Iceberg v2, Parquet + snappy y **copy-on-write**, sin archivos de borrado, para que Redshift Spectrum las lea sin problemas. Parámetros opcionales del job: `--validar_manifiestos`, `--dias_snapshots`, `--database`, `--ubicacion`.

Para actualizar el código: editar `etl/glue/logistica_uy_fact_dim.py` y subirlo:

```powershell
aws s3 cp etl/glue/logistica_uy_fact_dim.py s3://datalake-humanova/libs/logistica/glue/logistica_uy_fact_dim.py
```

Si cambia el **tipo** de una columna, `MERGE` no lo hace solo: hay que borrar la tabla (`DROP TABLE logistica.<tabla>` en Athena y su carpeta en curated), volver a ejecutar el job y recrear la vista en Redshift.

## 8. Redshift: `dtm_logistica`

Mismo patrón que `dtm_finanzas`. Script completo en `sql/redshift/dtm_logistica.sql`.

| Objeto | Detalle |
| --- | --- |
| `ext_logistica` | Esquema externo sobre la BD `logistica` del Glue Data Catalog, `IAM_ROLE 'SESSION'` |
| `uru.dim_*`, `uru.fact_*` | 9 vistas materializadas `SELECT <columnas> FROM ext_logistica.<tabla>` (sin `hash_fila`) |
| `uru.refrescar_logistica()` | Procedimiento `SECURITY DEFINER` que refresca las 9 vistas |
| Permisos | `IAMR:rol-step-function`: USAGE en `uru`, SELECT en las vistas, EXECUTE en el procedimiento |
| Dueño | `IAM:denis` (vistas, esquemas y procedimiento) |

Ejemplo:

```sql
SELECT e.nombre_estado, count(*) AS entregas, sum(f.bultos) AS bultos
FROM uru.fact_entrega f
JOIN uru.dim_estado_entrega e ON e.estado_entrega_id = f.estado_entrega_id
JOIN uru.fact_ruta r ON r.ruta_id = f.ruta_id
WHERE r.fecha_programacion >= '2026-12-01'
GROUP BY 1 ORDER BY 2 DESC;
```

## 9. Automatización: stack `logistica-uy-automatizacion`

Mismo patrón que `finanzas-cuentamayor-automatizacion`. Reutiliza roles existentes; no se crearon ni modificaron permisos IAM ni la configuración del bucket.

| Recurso | Detalle |
| --- | --- |
| Regla EventBridge `logistica-uy-s3` | `Object Created` en `raw/country/uy/logistica/_control/year=*/month=*/manifest.json` |
| Lambda `logistica-uy-dispatch` | Rol `BI_LAMBDA_BASIC_EXECUTION`. Inicia el Step Function, salvo que ya haya una ejecución en su espera inicial (así, cuando llegan dos manifiestos, se hace una sola carga) |
| Step Function `logistica-uy` | Rol `rol-step-function`. Espera 10 min → Glue (`.sync`; si hay otro corriendo, reintenta cada minuto; si falla, 2 reintentos cada 10 min) → `CALL uru.refrescar_logistica()` → espera a que termine |

Para recargar a mano, ejecutar el Step Function `logistica-uy` desde la consola con la entrada:

```json
{"espera_segundos": 0}
```

Para cambiar la plantilla:

```powershell
aws cloudformation deploy --template-file infra/logistica_uy_automatizacion.yaml --stack-name logistica-uy-automatizacion
```

## 10. Operación

| Necesito… | Cómo |
| --- | --- |
| Saber si corrió la extracción | En MET: `logs\logistica_uy.log` (debe terminar en `Fin correcto`) o `Get-ScheduledTaskInfo` |
| Saber si se actualizaron Athena y Redshift | Consola de Step Functions → `logistica-uy` → última ejecución en verde |
| Ver qué cargó el ETL | Último `run-*.json` en `audit/etl_runs/country/uy/logistica/` |
| Recargar fact/dim y Redshift ya | Ejecutar `logistica-uy` con `{"espera_segundos": 0}` |
| Reprocesar un mes cerrado desde SIM | En MET borrar `AAAA-MM.ok` de la carpeta de checkpoints y ejecutar el incremental (o el histórico si es anterior a dic-2026). El resto se dispara solo |
| Volver a cargar todo el histórico desde SIM | Borrar las marcas `.ok` y ejecutar `cargar_logistica_uy.py historico` |
| Actualizar el programa en MET | Copiar `cargar_logistica_uy.py`, `logistica_uy\`, `requirements.txt` y `registrar_tarea.ps1` sin pisar el `.env` |
| Cambiar la frecuencia de la carga | `registrar_tarea.ps1 -IntervaloMinutos 120` (mínimo 30) |

## 11. Validaciones realizadas

| Prueba | Resultado |
| --- | --- |
| Pruebas unitarias del programa (dominio, CSV, conexión, caso de uso) | 7/7 correctas |
| Carga manual de diciembre como Administrator en MET | Correcta: 3 archivos + manifiesto |
| Histórico en S3 | 72 meses × 3 conjuntos + 72 manifiestos; datos desde dic-2021 |
| Filas raw | rutas 14.086 · entregas 92.817 · documentos 180.253 |
| Filas en fact | fact_ruta 14.086 · fact_entrega 92.776 (−41 duplicados) · fact_documento 180.247 (−6 por ruta repetida) |
| Integridad | 0 entregas sin ruta, 0 entregas sin documento, 0 claves sin su dimensión |
| Redshift | Conteos de las 9 vistas idénticos a Athena; `refrescar_logistica()` correcto |
| Idempotencia | Varias ejecuciones seguidas del job sin duplicar filas; sin cambios en origen no se reescriben filas |
| Automatización | La Lambda descarta el segundo evento; el Step Function completo terminó en `SUCCEEDED` (≈6 min) |

## 12. Calidad de datos a revisar con el negocio

- **Bultos fuera de rango:** la entrega 92956 (guía A-0313738, noviembre 2026) tiene 217.215 bultos e infla el total de ese mes.
- **Tiempo en ruta:** en muchas rutas el inicio y el fin se registran casi a la vez (mediana de 5 minutos). `minutos_en_ruta` no es confiable.
- **Sin códigos maestros:** SIM no trae códigos de cliente, conductor ni ubicación. Un cambio de nombre genera un elemento nuevo en la dimensión. Se podría cruzar con un maestro de clientes de Uruguay si existe.
- **Cambios tardíos:** cada mes se relee hasta el día 7 del mes siguiente. Un cambio en SIM posterior a esa fecha no llega al lake.

## 13. Pendientes

1. **Deshabilitar el job de SQL Agent `UY_Logistica_SIM_Raw_S3`** en MET: sigue habilitado con la programación `UY_Logistica_SIM_Cada_Hora` y falla cada hora (Agent no encuentra Python). No sube nada, pero ensucia el historial. El histórico ya está deshabilitado.
2. **Dueño de los objetos de Redshift:** las vistas y el procedimiento son de `IAM:denis`, igual que en finanzas. Si ese usuario se elimina, el refresco deja de funcionar. Conviene que el dueño sea una cuenta técnica.
3. **Seguridad (fuera de este proceso):** varios jobs de Glue existentes (`cargaInicial*`) tienen la contraseña de SQL en texto plano en sus parámetros. Conviene pasarla a Secrets Manager.
4. **Permisos del conector de AWS de Claude (`MCP-AWS`):** es de solo lectura (sin Glue, Athena ni Redshift). Todo se creó con el perfil local `denis`.
5. `sql/ejecutar_athena.py` quedó de cuando existían tablas raw en el catálogo; ya no se usa.

## 14. Cronología (17 de diciembre de 2026)

1. Se revisó el script original (un solo archivo, sin configuración de credenciales SQL) y se reescribió con **arquitectura hexagonal** y configuración por `.env` (autenticación de Windows o SQL).
2. Se ejecutó el **histórico** (71 meses) y se dejó el incremental para diciembre en adelante.
3. Se decidió mantener **CSV.gz** en raw: Athena lo lee directamente y cobra sobre bytes comprimidos.
4. Se probó la ejecución por SQL Agent: falla por permisos de la cuenta del servicio y por la identidad AWS. Se pasó al **Programador de tareas** como Administrator, con logs a archivo y reintentos en Python.
5. Se fijó la ejecución a las **00:00 del servidor** (02:00 Montevideo) en vez de expresarla en hora de Montevideo. El 28 de diciembre se cambió a cada hora.
6. Se perfilaron los 216 archivos del raw y se propuso el **modelo fact/dim** (3 fact, 6 dim), que se aprobó.
7. Se crearon primero tablas raw en Athena para validar. A pedido, se quitaron del catálogo: la BD `logistica` contiene solo fact y dim.
8. Se implementó el **job Glue** con Iceberg y `MERGE`. Se corrigieron la fecha de registro de rutas, el tipo de las fechas (sin zona horaria) y la normalización de distritos (mayúsculas y tildes).
9. Se creó **`dtm_logistica`** en Redshift con `ext_logistica` y las vistas materializadas en `uru`.
10. Se creó la **automatización** (EventBridge + Lambda + Step Function) con CloudFormation y se probó de punta a punta.

## 15. Archivos del repositorio

```
cargar_logistica_uy.py              entrada del programa de extracción
logistica_uy/                       paquete hexagonal (dominio, aplicación, adaptadores, config)
tests/test_logistica.py             pruebas unitarias
requirements.txt                    boto3, pyodbc, tzdata
.env.example                        plantilla de configuración (.env no se versiona)
registrar_tarea.ps1                 registra la tarea de cada hora en MET
etl/glue/logistica_uy_fact_dim.py   job Glue raw → fact/dim Iceberg
etl/glue/logistica_uy_fact_dim.job.json  definición del job
sql/redshift/dtm_logistica.sql      esquema externo, vistas materializadas, procedimiento y permisos
infra/logistica_uy_automatizacion.yaml   EventBridge + Lambda + Step Function
respaldo_msdb/                      paso original de los jobs de SQL Agent (para restaurar)
Operacion_Logistica_UY.md           este documento
```
