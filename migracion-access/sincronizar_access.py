#!/usr/bin/env python3
"""
Copia tablas de archivos de Access (.accdb / .mdb) a PostgreSQL.

Se puede correr las veces que quieras: cada vez deja cada tabla de
PostgreSQL igual a la de Access (altas, cambios y bajas incluidas).

Uso:
    python sincronizar_access.py ruta/archivo1.accdb ruta/archivo2.accdb
    python sincronizar_access.py --db postgresql://localhost/datos archivo.accdb
    python sincronizar_access.py --tablas "Clientes,Ventas" archivo.accdb

Cada archivo va a su propio esquema de PostgreSQL, con el nombre del
archivo: "Ventas 2024.accdb" -> esquema ventas_2024.

Requisitos: mdbtools (brew install mdbtools) y psycopg (pip install -r requirements.txt).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

try:
    import psycopg
    from psycopg import sql
except ImportError:
    sys.exit("Falta psycopg. Instálalo con:  pip install -r requirements.txt")

DB_POR_DEFECTO = os.environ.get("DATABASE_URL", "postgresql://localhost/datos")
FORMATO_FECHA = "%Y-%m-%d %H:%M:%S"
BLOQUE = 1024 * 1024  # se lee Access en bloques de 1 MB, sin cargar todo en memoria

BITACORA_DDL = """
CREATE TABLE IF NOT EXISTS public.bitacora_sincronizacion (
    id             BIGSERIAL PRIMARY KEY,
    fecha          TIMESTAMPTZ NOT NULL DEFAULT now(),
    archivo        TEXT NOT NULL,
    tabla          TEXT NOT NULL,
    filas_access   BIGINT,
    filas_postgres BIGINT,
    segundos       NUMERIC(10, 1),
    estado         TEXT NOT NULL,
    error          TEXT
)
"""


def entorno_utf8():
    """mdbtools necesita un locale UTF-8 para nombres con acentos o ñ."""
    env = dict(os.environ)
    actual = env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG") or ""
    if "UTF-8" not in actual.upper().replace("UTF8", "UTF-8"):
        env["LC_ALL"] = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    env["LC_NUMERIC"] = "C"  # punto decimal siempre, aunque la Mac esté en español
    return env


ENV = entorno_utf8()


def mdb(*args):
    r = subprocess.run(["mdb-" + args[0], *args[1:]], capture_output=True, env=ENV)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip())
    return r.stdout.decode("utf-8")


def nombre_esquema(archivo: Path) -> str:
    base = unicodedata.normalize("NFKD", archivo.stem).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "access"
    return base if not base[0].isdigit() else "a_" + base


def ddl_de_tabla(archivo: Path, tabla: str):
    """Pide a mdbtools el CREATE TABLE para PostgreSQL y lo separa en partes."""
    ddl = mdb("schema", "-T", tabla, "--drop-table", "--no-relations", str(archivo), "postgres")
    ddl = re.sub(r"^SET client_encoding.*$", "", ddl, flags=re.M)
    m = re.search(r'CREATE TABLE IF NOT EXISTS (".*?")', ddl)
    if not m:
        raise RuntimeError(f"mdbtools no devolvió la estructura de la tabla {tabla!r}")
    nombre_pg = m.group(1)  # nombre tal como mdbtools lo crea (en minúsculas y entre comillas)
    # Los índices y la llave primaria se crean después de cargar: es mucho más rápido.
    tabla_ddl, _, indices_ddl = ddl.partition("-- CREATE INDEXES ...")
    autonumericos = re.findall(r'^\s*(".*?")\s+SERIAL\b', tabla_ddl, flags=re.M)
    return nombre_pg, tabla_ddl, indices_ddl, autonumericos


def contar_access(archivo: Path, tabla: str) -> int:
    return int(mdb("count", str(archivo), tabla).strip())


def sincronizar_tabla(conn, archivo: Path, esquema: str, tabla: str):
    inicio = time.time()
    filas_access = contar_access(archivo, tabla)
    nombre_pg, tabla_ddl, indices_ddl, autonumericos = ddl_de_tabla(archivo, tabla)

    # Todo dentro de una transacción: si algo falla, la tabla anterior queda intacta,
    # y quien esté consultando sigue viendo los datos viejos hasta el final.
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(esquema)))
        cur.execute(tabla_ddl)

        with tempfile.TemporaryFile() as errores:
            exportar = subprocess.Popen(
                ["mdb-export", "-D", FORMATO_FECHA, "-T", FORMATO_FECHA, "-b", "strip",
                 str(archivo), tabla],
                stdout=subprocess.PIPE, stderr=errores, env=ENV,
            )
            try:
                with cur.copy(f"COPY {nombre_pg} FROM STDIN WITH (FORMAT csv, HEADER true)") as copy:
                    while bloque := exportar.stdout.read(BLOQUE):
                        copy.write(bloque.replace(b"\x00", b""))  # PostgreSQL no acepta el carácter nulo
            finally:
                if exportar.poll() is None:  # si algo falló a la mitad, no dejar mdb-export colgado
                    exportar.kill()
                exportar.stdout.close()
            filas_pg = cur.rowcount
            if exportar.wait() != 0:
                errores.seek(0)
                raise RuntimeError(f"mdb-export falló: {errores.read().decode('utf-8', 'replace').strip()}")

        if indices_ddl.strip():
            cur.execute(indices_ddl)
        # Para que los autonuméricos sigan desde el último número si luego se captura en PostgreSQL.
        for col in autonumericos:
            cur.execute(
                f"SELECT setval(pg_get_serial_sequence(%s, %s), "
                f"COALESCE((SELECT max({col}) FROM {nombre_pg}), 0) + 1, false)",
                (f"{sql.Identifier(esquema).as_string(conn)}.{nombre_pg}", col.strip('"')),
            )
        cur.execute(f"ANALYZE {nombre_pg}")

        if filas_pg != filas_access:
            raise RuntimeError(
                f"No cuadran las filas: Access tiene {filas_access:,} y se copiaron {filas_pg:,}"
            )

    return filas_access, filas_pg, time.time() - inicio


def registrar(conn, archivo, tabla, filas_access, filas_pg, segundos, estado, error=None):
    conn.execute(
        "INSERT INTO public.bitacora_sincronizacion "
        "(archivo, tabla, filas_access, filas_postgres, segundos, estado, error) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (str(archivo), tabla, filas_access, filas_pg, round(segundos, 1), estado, error),
    )


def main():
    p = argparse.ArgumentParser(description="Copia tablas de Access a PostgreSQL.")
    p.add_argument("archivos", nargs="+", type=Path, help="archivos .accdb o .mdb")
    p.add_argument("--db", default=DB_POR_DEFECTO,
                   help=f"conexión a PostgreSQL (por defecto {DB_POR_DEFECTO})")
    p.add_argument("--tablas", help="solo estas tablas, separadas por comas")
    args = p.parse_args()

    if not shutil.which("mdb-export"):
        sys.exit("No encuentro mdbtools. En Mac instálalo con:  brew install mdbtools")

    solo = {t.strip() for t in args.tablas.split(",")} if args.tablas else None
    hubo_errores = False

    with psycopg.connect(args.db, autocommit=True) as conn:
        conn.execute(BITACORA_DDL)

        for archivo in args.archivos:
            if not archivo.exists():
                print(f"✗ No existe el archivo: {archivo}")
                hubo_errores = True
                continue
            esquema = nombre_esquema(archivo)
            conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(esquema)))
            tablas = [t for t in mdb("tables", "-1", str(archivo)).splitlines() if t.strip()]
            if solo:
                tablas = [t for t in tablas if t in solo]
            print(f"\n{archivo.name}  →  esquema \"{esquema}\"  ({len(tablas)} tablas)")

            for tabla in tablas:
                print(f"  {tabla} ...", end=" ", flush=True)
                inicio = time.time()
                try:
                    filas_access, filas_pg, seg = sincronizar_tabla(conn, archivo, esquema, tabla)
                    registrar(conn, archivo, tabla, filas_access, filas_pg, seg, "ok")
                    print(f"✓ {filas_pg:,} filas en {seg:.1f} s")
                except Exception as e:  # una tabla con problemas no detiene a las demás
                    hubo_errores = True
                    registrar(conn, archivo, tabla, None, None, time.time() - inicio, "error", str(e))
                    print(f"✗ ERROR: {e}")

    print("\nListo, con errores (revisa arriba)." if hubo_errores else "\nListo, todo cuadró.")
    sys.exit(1 if hubo_errores else 0)


if __name__ == "__main__":
    main()
