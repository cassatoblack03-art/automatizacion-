# Migrar Access (.accdb) a PostgreSQL en Mac

Este script copia todas las tablas de uno o varios archivos de Access a una base
PostgreSQL. Puedes correrlo las veces que quieras: cada vez deja PostgreSQL igual
a Access, con altas, cambios y bajas. Así la base se sigue alimentando.

Probado con una tabla de **4.5 millones de registros**: tardó unos **20 segundos**
y usó unos 40 MB de memoria. Al final compara el número de filas de Access contra
el de PostgreSQL de cada tabla, y si no cuadran la marca como error.

No necesitas Windows ni Microsoft Access: para leer los archivos usa **mdbtools**.

Después, `analizar_bases.py` revisa las tablas ya migradas y deja un informe y
consultas listas para usar en VS Code (sección 5).

---

## 1. Instalar lo necesario (una sola vez)

Abre la app **Terminal** y pega estos comandos uno por uno.

**Homebrew** (el instalador de programas para Mac), si no lo tienes:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

**mdbtools, PostgreSQL y Python:**

```bash
brew install mdbtools postgresql@18 python
brew services start postgresql@18
echo 'export PATH="$(brew --prefix postgresql@18)/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
createdb datos
```

`createdb datos` crea la base vacía donde van a llegar las tablas.

**VS Code:** descárgalo de https://code.visualstudio.com y agrega la extensión
**Python** de Microsoft. Para ver las tablas desde VS Code, agrega también la
extensión **PostgreSQL** de Microsoft. DBeaver o TablePlus también sirven.

## 2. Preparar la carpeta del proyecto

1. Copia esta carpeta `migracion-access` a tu Mac. Por ejemplo, en `~/migracion-access`.
2. Abre VS Code y entra a **File → Open Folder…**, luego elige esa carpeta.
3. Abre la terminal de VS Code con **Terminal → New Terminal** y ejecuta:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 3. Primera migración

Pon los archivos de Access en una carpeta, por ejemplo `~/access/`, y corre:

```bash
source .venv/bin/activate
python sincronizar_access.py ~/access/Ventas.accdb ~/access/Clientes.accdb
```

Verás algo así:

```
Ventas.accdb  →  esquema "ventas"  (3 tablas)
  Ventas Históricas ... ✓ 4,500,000 filas en 19.1 s
  Productos ... ✓ 500,000 filas en 2.3 s
  ...
Listo, todo cuadró.
```

Cada archivo queda en su propio **esquema**, que es como una carpeta dentro de
PostgreSQL. `Ventas.accdb` queda en el esquema `ventas`. Los nombres de las
tablas y columnas pasan a **minúsculas**: `Ventas Históricas` se convierte en
`ventas."ventas históricas"`.

Ejemplo de consulta:

```sql
SELECT count(*) FROM ventas."ventas históricas";
```

Otras opciones:

```bash
# Solo algunas tablas
python sincronizar_access.py --tablas "Clientes,Productos" ~/access/Ventas.accdb

# Otra base o servidor
python sincronizar_access.py --db postgresql://usuario:clave@servidor/basedatos ~/access/Ventas.accdb
```

## 4. Que se siga alimentando sola

Hay dos formas de trabajar. Elige una:

### Opción A: siguen capturando en Access y PostgreSQL es la copia para consultas

Programa el script para que corra solo, por ejemplo **todas las noches a las 2 am**.
En la Terminal escribe `crontab -e` y pega esto, cambiando las rutas por las tuyas:

```
PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin
0 2 * * * cd ~/migracion-access && .venv/bin/python sincronizar_access.py ~/access/Ventas.accdb ~/access/Clientes.accdb >> sincronizacion.log 2>&1
```

Ten en cuenta:

- **Los archivos de Access tienen que llegar a la Mac.** Si tu amigo captura en
  una PC con Windows, compartan una carpeta de OneDrive, Dropbox o Google Drive,
  o una carpeta de red. Programa la copia para un horario en que nadie tenga
  Access abierto: un archivo copiado a media captura puede salir incompleto.
- **No edites las tablas en PostgreSQL.** Cada noche se reemplazan con lo que
  diga Access.
- macOS no deja que las tareas programadas lean las carpetas Documentos,
  Escritorio ni Descargas. Pon los archivos en otra carpeta, como `~/access`.
  Si tienen que quedarse ahí, dale "Acceso total al disco" a `cron` en
  **Ajustes del Sistema → Privacidad y seguridad**.
- Cada corrida queda registrada en la tabla `public.bitacora_sincronizacion`:
  fecha, tabla, filas, segundos y errores. Para ver las últimas:

  ```sql
  SELECT * FROM public.bitacora_sincronizacion ORDER BY id DESC LIMIT 20;
  ```

### Opción B: dejar Access y capturar directo en PostgreSQL

Corre la migración **una sola vez**. Desde ahí se captura en PostgreSQL. Los
autonuméricos ya quedan listos para seguir desde el último número de Access.

Para capturar pueden usar los mismos formularios de Access, vinculando sus
tablas a PostgreSQL con el driver ODBC (psqlODBC), o hacer una app nueva. En
esta opción **ya no se vuelve a correr el script**, porque borraría lo capturado
en PostgreSQL.

## 5. Consultar las bases

### Conectar VS Code a la base

Con la extensión **PostgreSQL** de Microsoft, dale clic al icono del elefante en
la barra lateral y luego a **Add Connection**:

- **Server:** `localhost`
- **User:** tu usuario de la Mac (si no lo sabes, escribe `whoami` en la Terminal)
- **Password:** vacío
- **Database:** `datos`

### Consultas listas para usar

Después de migrar, corre:

```bash
source .venv/bin/activate
python analizar_bases.py
```

Tarda segundos (unos 6 con una tabla de 4.5 millones de filas) y deja:

- **`informe_bases.md`**: qué tablas hay, qué tiene cada columna, qué tablas se
  relacionan entre sí y qué conviene revisar (folios repetidos, fechas raras,
  ventas de clientes que ya no existen, valores negativos…). No copia textos de
  las tablas, solo estructura, conteos, y mínimos y máximos de fechas y números.
- **`consultas/`**: un archivo `.sql` por tabla con consultas ya probadas:
  totales por año y por mes, cada mes contra el mismo mes del año anterior,
  totales por sucursal o categoría, top 20 de clientes y productos, clientes
  que dejaron de comprar, productos que nunca se vendieron, búsquedas, etc.
- **`mis_consultas.sql`**: para tus propias consultas. Nunca se sobrescribe.

Abre un archivo de `consultas/`, selecciona **una** consulta (desde su comentario
hasta el punto y coma) y córrela con el botón ▶. Los resultados se pueden
exportar a Excel o CSV.

Vuelve a correr `analizar_bases.py` cuando cambie la estructura en Access (tablas
o columnas nuevas). Los archivos de `consultas/` se vuelven a generar.

Ten en cuenta:

- Los nombres quedaron en minúsculas, y si tienen espacios o acentos van entre
  comillas dobles: `SELECT * FROM ventas."ventas históricas";`
- Con la **opción A** no crees vistas, índices ni tablas propias que dependan de
  las migradas. Cada noche esas tablas se borran y se vuelven a crear, y una
  vista pegada a una de ellas hace que su sincronización falle.

## Qué se migra y qué no

| Se migra | No se migra |
|---|---|
| Todas las tablas con sus datos | Consultas, formularios, reportes y macros de Access |
| Tipos de dato: texto, números, moneda, fechas, sí/no, memo | Imágenes y adjuntos (campos OLE o "Datos adjuntos"); la columna queda vacía |
| Llave primaria e índices | Relaciones entre tablas (llaves foráneas) |
| Acentos y ñ, en nombres y en datos | |

## Problemas comunes

| Mensaje | Qué hacer |
|---|---|
| `No encuentro mdbtools` | `brew install mdbtools` |
| `Falta psycopg` | Activa el entorno: `source .venv/bin/activate` y luego `pip install -r requirements.txt` |
| `connection refused` o `database "datos" does not exist` | `brew services start postgresql@18` y luego `createdb datos` |
| Error al leer el archivo, o 0 tablas | Si el .accdb tiene **contraseña**, quítala en Access (Archivo → Información → Descifrar base de datos). mdbtools no lee archivos cifrados. |
| Faltan tablas | Si el .accdb tiene **tablas vinculadas** a otro archivo, migra ese otro archivo, que es el que tiene los datos. |
| `No cuadran las filas` | Probablemente el archivo se copió mientras alguien capturaba. Vuelve a copiarlo y corre otra vez. Esa tabla en PostgreSQL no se tocó. |

Si una tabla falla, **las demás siguen** y la tabla con error se queda como
estaba en la corrida anterior: nunca queda a medias.
