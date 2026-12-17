# Logística Uruguay · carga raw de SIM a S3

Estado al 17 de diciembre de 2026. Se instalaron en SQL Server Agent los dos jobs y se verificó su configuración en msdb. Ambos están deshabilitados. No se publicó ningún archivo de datos en S3 durante estas pruebas.

## Ejecución

| Job en SRV01SQLBIPE | Ventana | Frecuencia |
| --- | --- | --- |
| UY_Logistica_SIM_Raw_S3_Historico | Enero de 2021 a noviembre de 2026, ambos inclusive. 71 meses | Manual, una carga inicial |
| UY_Logistica_SIM_Raw_S3 | Diciembre de 2026 en adelante | Cada hora en punto, las 24 horas, al habilitar el job |

Cada job contiene una copia del programa Python en su paso de Agent. PowerShell inicia Python y elimina la copia temporal al finalizar. Para actualizar el código, sincronizar el paso de ambos jobs con cargar_logistica_uy.py. Las programaciones de SQL Agent se expresan en hora del servidor. El período de consulta usa la fecha de Montevideo.

Python ejecuta secuencialmente los modos 1, 2 y 3 de [10.101.3.180].[sim].[BI].[usp_seguimiento_transporte] desde MET, con los demás argumentos '1', cadena vacía y fechas dd-MM-yyyy. Lee en bloques de 1.000 filas. Una ejecución horaria vuelve a consultar el mes abierto hasta el día de ejecución. Relee el mes anterior durante los primeros siete días del siguiente y hace una última lectura al cerrarlo. Si el servidor estuvo detenido, recorre los meses pendientes desde diciembre de 2026.

## Código (arquitectura hexagonal)

Desde el 17 de diciembre de 2026 el programa ya no es un solo archivo. `cargar_logistica_uy.py` es solo el punto de entrada y la lógica vive en el paquete `logistica_uy/`:

- `domain/`: ventanas mensuales, regla de relectura de 7 días y manifiesto. Sin dependencias.
- `application/`: puertos (`FuenteLogistica`, `SerializadorArchivo`, `AlmacenObjetos`, `RegistroCheckpoints`, `Reloj`) y el caso de uso `CargarLogistica`.
- `adapters/outbound/`: SQL Server (pyodbc), CSV gzip, S3 (boto3), checkpoints en disco y reloj.
- `adapters/inbound/cli.py`: CLI y raíz de composición.
- `config.py`: lee variables `LOGISTICA_*` del entorno o de un `.env` (ver `.env.example`).

Por eso el paso de Agent ya no puede contener una copia del script: debe ejecutar `python <carpeta desplegada>\cargar_logistica_uy.py historico|incremental` sobre una carpeta con el paquete completo. `--probar-conexion` valida SQL y AWS sin extraer ni publicar. Tests: `python -m unittest discover -s tests`.

Credenciales SQL: sin `LOGISTICA_SQL_USER` se usa autenticación integrada de Windows (cuenta del servicio Agent). Con `LOGISTICA_SQL_USER` y `LOGISTICA_SQL_PASSWORD` se usa autenticación SQL. La contraseña va en variables de entorno o en `.env` con permisos restringidos a la cuenta del servicio, nunca en el código ni en msdb.

## Particiones Hive y reintentos

Bucket datalake-humanova. Bajo raw/country/uy/logistica/ se conservan tres conjuntos separados. Para noviembre de 2026:

- rutas/year=2026/month=11/rutas.csv.gz
- entregas/year=2026/month=11/entregas.csv.gz
- documentos/year=2026/month=11/documentos.csv.gz
- _control/year=2026/month=11/manifest.json

Año y mes representan el intervalo consultado al procedimiento. Los CSV son UTF-8 con cabecera. Un mes vacío produce solo la cabecera. La escritura distingue NULL sin comillas de texto vacío entre comillas. Las tres extracciones terminan en un directorio temporal antes de iniciar la subida. Cada reintento usa las mismas claves de S3. El manifiesto se publica al final con límites de fecha, hora UTC, filas, columnas y SHA-256 de cada archivo comprimido.

S3 publica los objetos individualmente. Un consumidor futuro debe comprobar el manifiesto y los tres hashes para detectar una lectura durante una actualización o una carga interrumpida. Una vez confirmado un mes cerrado, se crea un archivo YYYY-MM.ok en el directorio de datos locales del usuario del servicio, bajo UY_Logistica_SIM_Raw_S3/checkpoints. Borrar solo la marca del mes que se quiere reprocesar y volver a iniciar su job. Una pérdida de las marcas provoca relectura y escritura sobre las mismas claves. Cada paso admite dos reintentos separados por diez minutos.

## Validación realizada

- La cuenta de Agent pudo ejecutar el procedimiento en el servidor vinculado. La prueba de extracción y compresión en el servidor se hizo con .NET/PowerShell.
- El 23 y el 24 de noviembre de 2026, las consultas individuales sumaron lo mismo que la consulta conjunta en los tres modos.
- Enero de 2021: 0 rutas, 0 entregas y 0 documentos. Noviembre de 2026: 271 rutas, 1.700 entregas y 3.094 documentos.
- Se probaron localmente en Python las ventanas mensuales y la generación de CSV gzip, incluidos valores nulos, comas, saltos de línea, ceros iniciales y hash.
- La lectura del prefijo S3 mostró el objeto de carpeta. El servicio de Agent y el mecanismo CLI usado por SAP se identificaron ante STS como el rol CLOUDWATCH_EC2_WINDOWS. La consulta IAM GetUser fue denegada para ese rol. No se verificaron la existencia ni los permisos efectivos del usuario s3-uploader.
- Python no se encontró en el PATH de Agent. La transferencia real desde el programa Python queda pendiente.

## Puesta en marcha

1. Hacer accesible Python 3.12 o posterior al servicio de SQL Server Agent. Si ya hay una instalación, definir LOGISTICA_PYTHON con la ruta a python.exe visible para el servicio. Instalar en ese intérprete boto3, pyodbc y tzdata, y disponer de Microsoft ODBC Driver 17 o 18. El valor por defecto usa autenticación integrada hacia SRV01SQLBIPE. LOGISTICA_SQL_CONNECTION permite configurar otro DSN o el nombre certificado del servidor.
2. Proporcionar a esa cuenta de servicio un perfil AWS llamado s3-uploader o indicar su nombre en LOGISTICA_AWS_PROFILE. También admite la cadena predeterminada de boto3 si STS devuelve el usuario esperado. No guardar claves en Python, en msdb ni en este documento. Un nombre de usuario IAM por sí solo no proporciona credenciales. El usuario debe tener s3:PutObject sobre arn:aws:s3:::datalake-humanova/raw/country/uy/logistica/*. Si el bucket exige una clave KMS administrada por el cliente, verificar los permisos de esa clave para la carga.
3. Con las dependencias y el perfil disponibles, iniciar primero el incremental manualmente y comprobar los tres objetos y su manifiesto de diciembre. Iniciar el histórico y comprobar la publicación de los 71 manifiestos, incluidos los meses vacíos. Habilitar UY_Logistica_SIM_Raw_S3 para activar la programación horaria. El histórico queda manual.
4. Consultar el historial de cada job en SQL Server Agent. La unidad de reintento es el mes. Los datos de los tres modos se mantienen separados y no se deduplican ni se transforman en esta etapa.
