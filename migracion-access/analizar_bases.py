#!/usr/bin/env python3
"""
Analiza las tablas que llegaron de Access a PostgreSQL y prepara consultas
listas para usar.

Uso:
    python analizar_bases.py
    python analizar_bases.py --db postgresql://localhost/datos

Genera, en la carpeta donde lo corras:
    informe_bases.md   qué tablas hay, qué tiene cada columna, relaciones
                       entre tablas y posibles problemas en los datos.
    consultas/         un archivo .sql por tabla con consultas probadas.

El informe no copia textos de las tablas (nombres, descripciones, notas):
solo estructura, conteos, fechas y montos mínimos y máximos. Por eso se
puede compartir para pedir ayuda sin exponer datos de clientes.

Solo lee. No cambia ni crea nada dentro de PostgreSQL, así que no estorba a
sincronizar_access.py.
"""

import argparse
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

try:
    import psycopg
except ImportError:
    sys.exit("Falta psycopg. Instálalo con:  pip install -r requirements.txt")

DB_POR_DEFECTO = os.environ.get("DATABASE_URL", "postgresql://localhost/datos")

TIPOS_FECHA = {"date", "timestamp without time zone", "timestamp with time zone"}
TIPOS_NUMERO = {"smallint", "integer", "bigint", "numeric", "real", "double precision"}
TIPOS_TEXTO = {"character varying", "character", "text"}

# Palabras que, en el nombre de una columna, indican que es un identificador.
PAL_ID = re.compile(r"(^|[ _])(id|cve|clave|folio|codigo|cod|num|numero|no|rfc|curp|sku)([ _]|$)|^id|id$")
PAL_DINERO = re.compile(r"importe|total|monto|precio|costo|venta|saldo|pago|abono|cargo|iva|descuento|credito|subtotal|neto")
PAL_ETIQUETA = re.compile(r"nombre|razon|descripcion|denominacion|titulo|producto|articulo")
FECHA_RARA_ANTES = date(1950, 1, 1)


def sin_acentos(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def llave_nombre(texto: str) -> str:
    """'Id Cliente', 'id_cliente' e 'IdCliente' quedan igual, para encontrar relaciones."""
    return re.sub(r"[^a-z0-9]", "", sin_acentos(texto))


@dataclass
class Columna:
    nombre: str
    tipo: str
    escala: int | None
    nulos: float = 0.0          # fracción de filas vacías (0 a 1)
    distintos: int = 0          # cuántos valores distintos hay (aproximado)
    clase: str = ""             # fecha, dinero, cantidad, identificador, categoria, texto, si/no, vacia
    minimo: object = None
    maximo: object = None
    fechas_raras: int = 0
    negativos: int = 0
    repetidos: int | None = None   # valores que aparecen más de una vez (solo identificadores)
    filas_repetidas: int = 0


@dataclass
class Relacion:
    columna: str
    destino: "Tabla"
    columna_destino: str
    con_valor: int
    sin_pareja: int


@dataclass
class Tabla:
    esquema: str
    nombre: str
    bytes: int
    filas: int = 0
    llave: list = field(default_factory=list)
    columnas: list = field(default_factory=list)
    relaciones: list = field(default_factory=list)
    error: str | None = None

    def col(self, nombre):
        return next(c for c in self.columnas if c.nombre == nombre)

    def de_clase(self, *clases):
        return [c for c in self.columnas if c.clase in clases]


class Sql:
    """Escribe nombres de tablas y columnas como los pide PostgreSQL."""

    def __init__(self, conn):
        self.reservadas = {
            r[0] for r in conn.execute("SELECT word FROM pg_get_keywords() WHERE catcode <> 'U'")
        }

    def n(self, nombre: str) -> str:
        if re.fullmatch(r"[a-z_][a-z0-9_]*", nombre) and nombre not in self.reservadas:
            return nombre
        return '"' + nombre.replace('"', '""') + '"'

    def t(self, tabla: Tabla) -> str:
        return f"{self.n(tabla.esquema)}.{self.n(tabla.nombre)}"


# --------------------------------------------------------------------------- análisis

def listar_tablas(conn):
    filas = conn.execute(
        """
        SELECT table_schema, table_name,
               pg_total_relation_size(format('%I.%I', table_schema, table_name)::regclass)
        FROM information_schema.tables
        WHERE table_type = 'BASE TABLE'
          AND table_schema NOT IN ('pg_catalog', 'information_schema')
          AND NOT (table_schema = 'public' AND table_name = 'bitacora_sincronizacion')
        ORDER BY 1, 2
        """
    ).fetchall()
    return [Tabla(esquema=e, nombre=n, bytes=b) for e, n, b in filas]


def leer_estructura(conn, tabla: Tabla):
    for nombre, tipo, escala in conn.execute(
        "SELECT column_name, data_type, numeric_scale FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (tabla.esquema, tabla.nombre),
    ):
        tabla.columnas.append(Columna(nombre, tipo, escala))
    tabla.llave = [
        r[0] for r in conn.execute(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = format('%%I.%%I', %s::text, %s::text)::regclass AND i.indisprimary",
            (tabla.esquema, tabla.nombre),
        )
    ]


def leer_estadisticas(conn, tabla: Tabla, sql: Sql):
    """PostgreSQL ya calcula vacíos y valores distintos (ANALYZE); aquí solo se leen."""
    consulta = "SELECT attname, null_frac, n_distinct FROM pg_stats WHERE schemaname = %s AND tablename = %s"
    stats = conn.execute(consulta, (tabla.esquema, tabla.nombre)).fetchall()
    if not stats:
        conn.execute(f"ANALYZE {sql.t(tabla)}")
        stats = conn.execute(consulta, (tabla.esquema, tabla.nombre)).fetchall()
    # Número de filas aproximado (el exacto se cuenta después en medir).
    tabla.filas = max(0, int(conn.execute(
        "SELECT reltuples FROM pg_class WHERE oid = format('%%I.%%I', %s::text, %s::text)::regclass",
        (tabla.esquema, tabla.nombre),
    ).fetchone()[0]))
    por_nombre = {s[0]: s for s in stats}
    for c in tabla.columnas:
        if c.nombre in por_nombre:
            _, nulos, distintos = por_nombre[c.nombre]
            c.nulos = float(nulos)
            # n_distinct negativo significa "fracción de las filas"; positivo, número exacto.
            c.distintos = round(-distintos * tabla.filas) if distintos < 0 else int(distintos)


def clasificar(tabla: Tabla):
    for c in tabla.columnas:
        nombre = sin_acentos(c.nombre)
        unica = tabla.filas > 0 and c.distintos >= 0.9 * tabla.filas * (1 - c.nulos)
        if tabla.filas and c.nulos >= 0.999:
            c.clase = "vacia"
        elif c.tipo in TIPOS_FECHA:
            c.clase = "fecha"
        elif c.tipo == "boolean":
            c.clase = "si/no"
        elif c.tipo in TIPOS_NUMERO:
            if c.nombre in tabla.llave or PAL_ID.search(nombre) or (unica and c.tipo != "numeric"):
                c.clase = "identificador"
            elif PAL_DINERO.search(nombre) or (c.tipo == "numeric" and c.escala and c.escala >= 2):
                c.clase = "dinero"
            else:
                c.clase = "cantidad"
        elif c.tipo in TIPOS_TEXTO:
            if c.nombre in tabla.llave or PAL_ID.search(nombre):
                c.clase = "identificador"
            elif 2 <= c.distintos <= 100 and c.distintos <= tabla.filas / 5:
                c.clase = "categoria"
            elif unica and not PAL_ETIQUETA.search(nombre):
                c.clase = "identificador"
            else:
                c.clase = "texto"
        else:
            c.clase = "otro"


def medir(conn, tabla: Tabla, sql: Sql):
    """Una sola pasada por la tabla: filas, mínimos, máximos, fechas raras y negativos."""
    partes = ["count(*)"]
    medibles = tabla.de_clase("fecha", "dinero", "cantidad")
    for c in medibles:
        n = sql.n(c.nombre)
        partes += [f"min({n})", f"max({n})"]
        if c.clase == "fecha":
            partes.append(f"count(*) FILTER (WHERE {n} < DATE '{FECHA_RARA_ANTES}' OR {n} > current_date + 366)")
        else:
            partes.append(f"count(*) FILTER (WHERE {n} < 0)")
    fila = conn.execute(f"SELECT {', '.join(partes)} FROM {sql.t(tabla)}").fetchone()
    tabla.filas = fila[0]
    for i, c in enumerate(medibles):
        c.minimo, c.maximo, extra = fila[1 + 3 * i: 4 + 3 * i]
        if c.clase == "fecha":
            c.fechas_raras = extra
        else:
            c.negativos = extra


def buscar_repetidos(conn, tabla: Tabla, sql: Sql):
    """Identificadores que deberían ser únicos (folios, claves) y se repiten."""
    for c in tabla.de_clase("identificador"):
        if tabla.llave == [c.nombre] or tabla.filas == 0:
            continue
        casi_unica = c.distintos >= 0.5 * tabla.filas * (1 - c.nulos)
        if not casi_unica:
            continue
        n = sql.n(c.nombre)
        c.repetidos, c.filas_repetidas = conn.execute(
            f"SELECT count(*), coalesce(sum(veces), 0) FROM ("
            f"SELECT count(*) AS veces FROM {sql.t(tabla)} WHERE {n} IS NOT NULL "
            f"GROUP BY {n} HAVING count(*) > 1) x"
        ).fetchone()


def buscar_relaciones(conn, tablas, sql: Sql):
    """
    Access no siempre trae las relaciones, y la migración no las copia. Se buscan
    columnas con el mismo nombre (sin importar espacios, guiones o acentos) donde
    en la otra tabla son la llave, y se revisa que los valores de verdad coincidan.
    """
    for a in tablas:
        for ca in a.columnas:
            if ca.clase not in ("identificador", "cantidad", "categoria", "texto") or llave_nombre(ca.nombre) == "id":
                continue
            if a.llave == [ca.nombre]:
                continue  # la llave de una tabla apuntando a la llave de otra sería una copia, no una relación
            candidatas = []
            for b in tablas:
                if b is a or len(b.llave) != 1 or not b.filas:
                    continue
                cb = b.col(b.llave[0])
                if llave_nombre(cb.nombre) != llave_nombre(ca.nombre):
                    continue
                if (ca.tipo in TIPOS_TEXTO) != (cb.tipo in TIPOS_TEXTO):
                    continue
                na, nb = sql.n(ca.nombre), sql.n(cb.nombre)
                try:
                    con_valor, con_pareja = conn.execute(
                        f"SELECT count(a.{na}), count(b.{nb}) FROM {sql.t(a)} a "
                        f"LEFT JOIN {sql.t(b)} b ON b.{nb} = a.{na}"
                    ).fetchone()
                except psycopg.Error:
                    continue
                if con_valor and con_pareja >= 0.5 * con_valor:
                    candidatas.append((b.esquema == a.esquema, con_pareja / con_valor,
                                       Relacion(ca.nombre, b, cb.nombre, con_valor, con_valor - con_pareja)))
            if candidatas:
                # Una sola relación por columna: primero la del mismo archivo, luego la que más coincide.
                a.relaciones.append(max(candidatas, key=lambda x: x[:2])[2])


# --------------------------------------------------------------------------- consultas

def principal(columnas, preferida):
    """La columna 'principal' de una lista: la que tenga el nombre esperado, o la más llena."""
    if not columnas:
        return None
    for c in columnas:
        if preferida.search(sin_acentos(c.nombre)):
            return c
    return min(columnas, key=lambda c: c.nulos)


def etiqueta(tabla: Tabla):
    """La columna que mejor describe cada fila (nombre, descripción...)."""
    for c in tabla.de_clase("texto", "categoria"):
        if PAL_ETIQUETA.search(sin_acentos(c.nombre)):
            return c
    return next((c for c in tabla.de_clase("texto") if c.nulos < 0.5), None)


def consultas_de_tabla(t: Tabla, sql: Sql):
    """Lista de (título, explicación, consulta) para una tabla."""
    T = sql.t(t)
    F = principal(t.de_clase("fecha"), re.compile(r"^fecha$|fecha.*(venta|movimiento|operacion|registro)"))
    M = principal(t.de_clase("dinero"), re.compile(r"importe|total|monto|venta")) or principal(t.de_clase("cantidad"), re.compile(r"cantidad|piezas|unidades"))
    cats = sorted(t.de_clase("categoria"), key=lambda c: c.distintos)[:3]
    q = []
    n = sql.n
    total = f"sum({n(M.nombre)}) AS total_{re.sub(r'[^a-z0-9]+', '_', sin_acentos(M.nombre)).strip('_')}" if M else None
    orden = f"ORDER BY {n(F.nombre)} DESC" if F else (f"ORDER BY {', '.join(n(k) for k in t.llave)} DESC" if t.llave else "")

    q.append(("Ver las últimas 100 filas", "Para darte una idea de qué hay en la tabla.",
              f"SELECT *\nFROM {T}\n{orden}\nLIMIT 100;"))
    if t.filas == 0:
        return q  # tabla vacía: no hay nada que resumir

    if F:
        f = n(F.nombre)
        q.append((f"Cuántas filas hay por año{' y cuánto suman' if M else ''}",
                  f"Agrupa por el año de «{F.nombre}».",
                  f"SELECT extract(year FROM {f})::int AS año,\n       count(*) AS filas"
                  f"{',' + chr(10) + '       ' + total if M else ''}\n"
                  f"FROM {T}\nGROUP BY 1\nORDER BY 1;"))
        q.append(("Mes por mes del último año con datos",
                  "Toma el año de la fecha más reciente de la tabla.",
                  f"SELECT date_trunc('month', {f})::date AS mes,\n       count(*) AS filas"
                  f"{',' + chr(10) + '       ' + total if M else ''}\n"
                  f"FROM {T}\nWHERE {f} >= date_trunc('year', (SELECT max({f}) FROM {T}))\n"
                  f"GROUP BY 1\nORDER BY 1;"))
        if M:
            m = n(M.nombre)
            q.append((f"Cada mes contra el mismo mes del año anterior",
                      f"Suma «{M.nombre}» por mes y calcula cuánto subió o bajó en porcentaje.",
                      f"WITH por_mes AS (\n    SELECT date_trunc('month', {f})::date AS mes, sum({m}) AS total\n"
                      f"    FROM {T}\n    GROUP BY 1\n)\n"
                      f"SELECT a.mes,\n       a.total,\n       b.total AS total_año_anterior,\n"
                      f"       round(100.0 * (a.total - b.total) / nullif(b.total, 0), 1) AS cambio_pct\n"
                      f"FROM por_mes a\nLEFT JOIN por_mes b ON b.mes = a.mes - interval '1 year'\nORDER BY a.mes;"))
        q.append(("Filtrar por un rango de fechas",
                  "Cambia las dos fechas. La primera se incluye; la segunda no.",
                  f"SELECT *\nFROM {T}\nWHERE {f} >= DATE '2024-01-01'\n  AND {f} <  DATE '2025-01-01'\n"
                  f"ORDER BY {f}\nLIMIT 1000;"))

    for c in cats:
        cn = n(c.nombre)
        medida = (f",\n       {total},\n       round(100.0 * sum({n(M.nombre)}) / nullif(sum(sum({n(M.nombre)})) OVER (), 0), 1) AS pct_del_total"
                  if M else "")
        q.append((f"Totales por «{c.nombre}»", "Con el porcentaje que representa cada uno.",
                  f"SELECT {cn},\n       count(*) AS filas,\n       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct_filas"
                  f"{medida}\nFROM {T}\nGROUP BY 1\nORDER BY {'4' if M else '2'} DESC;"))

    if F and cats and F.maximo:
        c = cats[0]
        ultimo = F.maximo.year
        años = [y for y in (ultimo - 2, ultimo - 1, ultimo) if F.minimo and y >= F.minimo.year]
        if len(años) >= 2:
            valor = n(M.nombre) if M else "1"
            cols = ",\n".join(f"       sum({valor}) FILTER (WHERE extract(year FROM {n(F.nombre)}) = {y}) AS \"{y}\"" for y in años)
            q.append((f"«{c.nombre}» en los últimos {len(años)} años, lado a lado",
                      f"{'Suma de «' + M.nombre + '»' if M else 'Número de filas'} por año. Para ver quién crece y quién baja.",
                      f"SELECT {n(c.nombre)},\n{cols}\nFROM {T}\nGROUP BY 1\nORDER BY \"{años[-1]}\" DESC NULLS LAST;"))

    for r in t.relaciones:
        B, kb, ka = sql.t(r.destino), n(r.columna_destino), n(r.columna)
        et = etiqueta(r.destino)
        sel = f"b.{kb}" + (f", b.{n(et.nombre)}" if et else "")
        grupo = "1, 2" if et else "1"
        nombre_b = r.destino.nombre
        if M:
            q.append((f"Top 20 de «{nombre_b}» por «{M.nombre}»",
                      f"Une esta tabla con «{nombre_b}» por «{r.columna}».",
                      f"SELECT {sel},\n       count(*) AS filas,\n       sum(a.{n(M.nombre)}) AS total\n"
                      f"FROM {T} a\nJOIN {B} b ON b.{kb} = a.{ka}\nGROUP BY {grupo}\nORDER BY total DESC NULLS LAST\nLIMIT 20;"))
        if F:
            f = n(F.nombre)
            q.append((f"«{nombre_b}» sin movimiento en los últimos 6 meses",
                      "Los que sí aparecían antes y dejaron de aparecer. Los 6 meses se cuentan desde la fecha más reciente de la tabla.",
                      f"SELECT {sel},\n       max(a.{f}) AS ultima_vez,\n       count(*) AS filas_en_total\n"
                      f"FROM {T} a\nJOIN {B} b ON b.{kb} = a.{ka}\nGROUP BY {grupo}\n"
                      f"HAVING max(a.{f}) < (SELECT max({f}) FROM {T}) - interval '6 months'\nORDER BY ultima_vez DESC;"))
        for c in sorted(r.destino.de_clase("categoria"), key=lambda c: c.distintos)[:2]:
            cb = n(c.nombre)
            medida = (f",\n       sum(a.{n(M.nombre)}) AS total,\n"
                      f"       round(100.0 * sum(a.{n(M.nombre)}) / nullif(sum(sum(a.{n(M.nombre)})) OVER (), 0), 1) AS pct_del_total"
                      if M else "")
            q.append((f"Totales por «{c.nombre}» de «{nombre_b}»",
                      f"Une esta tabla con «{nombre_b}» por «{r.columna}» y agrupa por su «{c.nombre}».",
                      f"SELECT b.{cb},\n       count(*) AS filas{medida}\n"
                      f"FROM {T} a\nJOIN {B} b ON b.{kb} = a.{ka}\nGROUP BY 1\nORDER BY {'3' if M else '2'} DESC;"))
        q.append((f"«{nombre_b}» que nunca aparecen en esta tabla", "",
                  f"SELECT b.*\nFROM {B} b\nWHERE NOT EXISTS (SELECT 1 FROM {T} a WHERE a.{ka} = b.{kb})\nLIMIT 100;"))
        if r.sin_pareja:
            q.append((f"Filas cuyo «{r.columna}» no existe en «{nombre_b}»",
                      f"Hoy hay {r.sin_pareja:,}. Pueden ser capturas con error o registros que se borraron de «{nombre_b}».",
                      f"SELECT a.*\nFROM {T} a\nWHERE a.{ka} IS NOT NULL\n  AND NOT EXISTS (SELECT 1 FROM {B} b WHERE b.{kb} = a.{ka})\nLIMIT 100;"))

    if M:
        m = n(M.nombre)
        q.append((f"Resumen de «{M.nombre}»", "Total, promedio, mediana (el valor de en medio) y extremos.",
                  f"SELECT count({m}) AS filas,\n       sum({m}) AS total,\n       round(avg({m}), 2) AS promedio,\n"
                  f"       percentile_cont(0.5) WITHIN GROUP (ORDER BY {m}) AS mediana,\n"
                  f"       min({m}) AS minimo,\n       max({m}) AS maximo\nFROM {T};"))
        q.append((f"Las 20 filas con mayor «{M.nombre}»", "",
                  f"SELECT *\nFROM {T}\nORDER BY {m} DESC NULLS LAST\nLIMIT 20;"))

    for c in t.de_clase("si/no")[:2]:
        medida = f",\n       {total}" if M else ""
        q.append((f"Cuántos sí y cuántos no en «{c.nombre}»", "",
                  f"SELECT {n(c.nombre)},\n       count(*) AS filas{medida}\nFROM {T}\nGROUP BY 1;"))

    for c in t.de_clase("identificador"):
        if c.repetidos:
            q.append((f"«{c.nombre}» repetidos",
                      f"Hoy hay {c.repetidos:,} valores repetidos en {c.filas_repetidas:,} filas. Si cada «{c.nombre}» debería ser único, revisa estos.",
                      f"SELECT {n(c.nombre)},\n       count(*) AS veces\nFROM {T}\nWHERE {n(c.nombre)} IS NOT NULL\n"
                      f"GROUP BY 1\nHAVING count(*) > 1\nORDER BY veces DESC\nLIMIT 100;"))

    buscables = [etiqueta(t), next((c for c in t.de_clase("identificador") if c.tipo in TIPOS_TEXTO), None)]
    vistos = set()
    for c in buscables:
        if not c or c.tipo not in TIPOS_TEXTO or c.nombre in vistos:
            continue
        vistos.add(c.nombre)
        q.append((f"Buscar en «{c.nombre}»",
                  "Cambia lo que está entre los signos %. No importan mayúsculas ni minúsculas.",
                  f"SELECT *\nFROM {T}\nWHERE {n(c.nombre)} ILIKE '%escribe aquí%'\nLIMIT 100;"))

    for c in t.de_clase("fecha"):
        if c.fechas_raras:
            q.append((f"Fechas raras en «{c.nombre}»",
                      f"Hay {c.fechas_raras:,} filas con fecha antes de {FECHA_RARA_ANTES.year} o de más de un año en el futuro. "
                      "En Access suele ser una fecha sin capturar (30/12/1899) o un error de captura.",
                      f"SELECT *\nFROM {T}\nWHERE {n(c.nombre)} < DATE '{FECHA_RARA_ANTES}'\n   OR {n(c.nombre)} > current_date + 366\nLIMIT 100;"))
    for c in t.de_clase("dinero", "cantidad"):
        if c.negativos:
            q.append((f"Valores negativos en «{c.nombre}»",
                      f"Hay {c.negativos:,}. Pueden ser devoluciones o cancelaciones; vale la pena confirmarlo.",
                      f"SELECT *\nFROM {T}\nWHERE {n(c.nombre)} < 0\nLIMIT 100;"))
    return q


def consultas_generales(tablas, sql: Sql, hay_bitacora: bool):
    union = "\nUNION ALL\n".join(
        f"SELECT '{t.esquema}' AS esquema, '{t.nombre.replace(chr(39), chr(39) * 2)}' AS tabla, count(*) AS filas FROM {sql.t(t)}"
        for t in tablas
    )
    ejemplo = tablas[0]
    q = [
        ("Todas las tablas y cuántas filas tiene cada una", "",
         f"{union}\nORDER BY filas DESC;"),
        ("Qué columnas tiene una tabla", "Cambia el esquema y el nombre de la tabla.",
         f"SELECT column_name AS columna, data_type AS tipo\nFROM information_schema.columns\n"
         f"WHERE table_schema = '{ejemplo.esquema}'\n  AND table_name = '{ejemplo.nombre.replace(chr(39), chr(39) * 2)}'\nORDER BY ordinal_position;"),
        ("En qué tablas hay una columna que se llame parecido a…", "Cambia «cliente» por lo que busques.",
         "SELECT table_schema AS esquema, table_name AS tabla, column_name AS columna\n"
         "FROM information_schema.columns\nWHERE column_name ILIKE '%cliente%'\n"
         "  AND table_schema NOT IN ('pg_catalog', 'information_schema')\nORDER BY 1, 2;"),
        ("Cuánto espacio ocupa cada tabla", "",
         "SELECT schemaname AS esquema, relname AS tabla,\n       pg_size_pretty(pg_total_relation_size(relid)) AS tamaño\n"
         "FROM pg_stat_user_tables\nORDER BY pg_total_relation_size(relid) DESC;"),
    ]
    if hay_bitacora:
        q.append(("Cuándo se sincronizó por última vez", "Si hay errores, aparecen en la columna «error».",
                  "SELECT fecha, archivo, tabla, filas_access, filas_postgres, segundos, estado, error\n"
                  "FROM public.bitacora_sincronizacion\nORDER BY id DESC\nLIMIT 20;"))
    return q


ENCABEZADO = """\
-- {titulo}
-- Generado por analizar_bases.py el {fecha}.
--
-- Cómo usarlo en VS Code (extensión PostgreSQL):
--   1. Conéctate a la base «datos» (arriba del archivo aparece la conexión).
--   2. Selecciona UNA consulta, desde su comentario hasta el punto y coma.
--   3. Córrela con el botón ▶ (Run Query).
--
-- Estas consultas solo leen: no cambian nada.
-- Este archivo se vuelve a generar cada vez que corres analizar_bases.py.
-- Tus propias consultas guárdalas en mis_consultas.sql, que no se toca.
"""


def escribir_consultas(conn, carpeta: Path, titulo: str, consultas, tabla: Tabla | None = None):
    """Prueba cada consulta con EXPLAIN (sin traer datos) y escribe el archivo."""
    texto = [ENCABEZADO.format(titulo=titulo, fecha=date.today().isoformat())]
    if tabla is not None and tabla.filas:
        texto.append(f"-- {tabla.filas:,} filas.\n")
    buenas = 0
    for i, (titulo_q, explicacion, consulta) in enumerate(consultas, 1):
        try:
            conn.execute("EXPLAIN " + consulta.rstrip(";"))
            bloque = consulta
            buenas += 1
        except psycopg.Error as e:
            error = str(e).strip().splitlines()[0]
            bloque = "\n".join("-- " + linea for linea in consulta.splitlines()) + f"\n-- (no se pudo probar: {error})"
        texto.append(f"\n-- {i}. {titulo_q}")
        if explicacion:
            texto.append(f"--    {explicacion}")
        texto.append(bloque + "\n")
    (carpeta / archivo_de(titulo)).write_text("\n".join(texto), encoding="utf-8")
    return buenas, len(consultas)


def archivo_de(titulo: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "_", sin_acentos(titulo)).strip("_") or "tabla") + ".sql"


# --------------------------------------------------------------------------- informe

def fmt(valor):
    if valor is None:
        return ""
    if hasattr(valor, "strftime"):
        return valor.strftime("%Y-%m-%d")
    if isinstance(valor, (int, float)) or type(valor).__name__ == "Decimal":
        return f"{valor:,}"
    return str(valor)


def tamaño(b: int) -> str:
    for unidad in ("bytes", "KB", "MB", "GB"):
        if b < 1024 or unidad == "GB":
            return f"{b:,.0f} {unidad}" if unidad == "bytes" else f"{b:,.1f} {unidad}"
        b /= 1024


CLASES = {
    "fecha": "fecha", "dinero": "dinero", "cantidad": "cantidad", "identificador": "identificador",
    "categoria": "categoría", "texto": "texto", "si/no": "sí/no", "vacia": "vacía", "otro": "otro",
}


def escribir_informe(ruta: Path, tablas, segundos: float):
    total_filas = sum(t.filas for t in tablas)
    l = [
        "# Informe de las bases",
        "",
        f"Generado el {date.today().isoformat()} por `analizar_bases.py` en {segundos:.1f} s.",
        "No incluye textos de las tablas (nombres, descripciones, notas): solo estructura, conteos,",
        "y mínimos y máximos de fechas y números.",
        "",
        f"**{len(tablas)} tablas, {total_filas:,} filas en total, {tamaño(sum(t.bytes for t in tablas))}.**",
        "",
        "| Esquema | Tabla | Filas | Tamaño | Llave |",
        "|---|---|---:|---:|---|",
    ]
    for t in tablas:
        l.append(f"| {t.esquema} | {t.nombre} | {t.filas:,} | {tamaño(t.bytes)} | {', '.join(t.llave) or '(sin llave)'} |")

    avisos = []
    for t in tablas:
        nombre_t = f"{t.esquema}.{t.nombre}"
        if t.error:
            avisos.append(f"- **{nombre_t}**: no se pudo analizar ({t.error}).")
            continue
        if not t.llave and t.filas:
            avisos.append(f"- **{nombre_t}** no tiene llave primaria: puede tener filas duplicadas.")
        for c in t.columnas:
            if c.clase == "vacia":
                avisos.append(f"- **{nombre_t}.{c.nombre}** está vacía. Si en Access tenía imágenes o adjuntos, esos no se migran.")
            if c.fechas_raras:
                avisos.append(f"- **{nombre_t}.{c.nombre}**: {c.fechas_raras:,} fechas antes de {FECHA_RARA_ANTES.year} o en el futuro.")
            if c.negativos:
                avisos.append(f"- **{nombre_t}.{c.nombre}**: {c.negativos:,} valores negativos (¿devoluciones?).")
            if c.repetidos:
                avisos.append(f"- **{nombre_t}.{c.nombre}**: {c.repetidos:,} valores repetidos en {c.filas_repetidas:,} filas.")
        for r in t.relaciones:
            if r.sin_pareja:
                avisos.append(f"- **{nombre_t}.{r.columna}**: {r.sin_pareja:,} filas apuntan a un «{r.columna_destino}» que no existe en {r.destino.nombre}.")

    relaciones = [(t, r) for t in tablas for r in t.relaciones]
    l += ["", "## Relaciones encontradas", ""]
    if relaciones:
        l += ["Access no siempre las guarda y la migración no las copia, así que se buscaron por nombre",
              "de columna y se comprobó que los valores coincidan.", "",
              "| Tabla | Columna | Apunta a | Coinciden |", "|---|---|---|---:|"]
        for t, r in relaciones:
            pct = 100 * (r.con_valor - r.sin_pareja) / r.con_valor
            l.append(f"| {t.esquema}.{t.nombre} | {r.columna} | {r.destino.esquema}.{r.destino.nombre}.{r.columna_destino} | {pct:.1f} % |")
    else:
        l.append("No se encontraron columnas que unan unas tablas con otras por su nombre.")

    l += ["", "## Para revisar", ""]
    l += avisos or ["Nada raro a primera vista."]

    for t in tablas:
        l += ["", f"## {t.esquema}.{t.nombre}", ""]
        if t.error:
            l.append(f"No se pudo analizar: {t.error}")
            continue
        l += [f"{t.filas:,} filas · {tamaño(t.bytes)} · llave: {', '.join(t.llave) or 'ninguna'}", "",
              "| Columna | Tipo | Parece ser | Vacíos | Distintos | Mínimo | Máximo |",
              "|---|---|---|---:|---:|---|---|"]
        for c in t.columnas:
            l.append(f"| {c.nombre} | {c.tipo} | {CLASES.get(c.clase, c.clase)} | {100 * c.nulos:.0f} % | "
                     f"{c.distintos:,} | {fmt(c.minimo)} | {fmt(c.maximo)} |")
    ruta.write_text("\n".join(l) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description="Analiza las tablas en PostgreSQL y prepara consultas.")
    p.add_argument("--db", default=DB_POR_DEFECTO, help=f"conexión a PostgreSQL (por defecto {DB_POR_DEFECTO})")
    p.add_argument("--salida", type=Path, default=Path("."), help="carpeta donde dejar el informe y las consultas")
    args = p.parse_args()

    inicio = time.time()
    carpeta = args.salida / "consultas"
    carpeta.mkdir(parents=True, exist_ok=True)

    with psycopg.connect(args.db, autocommit=True) as conn:
        conn.execute("SET statement_timeout = '10min'")
        sql = Sql(conn)
        tablas = listar_tablas(conn)
        if not tablas:
            sys.exit("No hay tablas. Primero corre sincronizar_access.py.")

        print(f"Analizando {len(tablas)} tablas…")
        for t in tablas:
            print(f"  {t.esquema}.{t.nombre} ...", end=" ", flush=True)
            try:
                leer_estructura(conn, t)
                leer_estadisticas(conn, t, sql)
                clasificar(t)
                medir(conn, t, sql)
                buscar_repetidos(conn, t, sql)
                print(f"✓ {t.filas:,} filas")
            except psycopg.Error as e:
                t.error = str(e).strip().splitlines()[0]
                print(f"✗ {t.error}")

        sanas = [t for t in tablas if not t.error]
        if not sanas:
            sys.exit("No se pudo analizar ninguna tabla (revisa los errores de arriba).")
        print("Buscando relaciones entre tablas…")
        buscar_relaciones(conn, sanas, sql)

        hay_bitacora = conn.execute("SELECT to_regclass('public.bitacora_sincronizacion') IS NOT NULL").fetchone()[0]
        buenas, todas = escribir_consultas(conn, carpeta, "General", consultas_generales(sanas, sql, hay_bitacora))
        for t in sanas:
            b, n = escribir_consultas(conn, carpeta, f"{t.esquema} {t.nombre}", consultas_de_tabla(t, sql), t)
            buenas, todas = buenas + b, todas + n

    mias = args.salida / "mis_consultas.sql"
    if not mias.exists():
        mias.write_text("-- Aquí guarda tus propias consultas. analizar_bases.py nunca cambia este archivo.\n", encoding="utf-8")

    informe = args.salida / "informe_bases.md"
    escribir_informe(informe, tablas, time.time() - inicio)
    print(f"\nListo en {time.time() - inicio:.1f} s.")
    print(f"  Informe:   {informe}")
    print(f"  Consultas: {carpeta}/  ({buenas} de {todas} probadas sin errores)")
    sys.exit(0 if buenas == todas and not any(t.error for t in tablas) else 1)


if __name__ == "__main__":
    main()
