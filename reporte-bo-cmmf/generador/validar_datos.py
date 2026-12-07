"""Validaciones de los datos de entrada del reporte BO CMMF.

Revisa las hojas 'Por linea SAP' y 'Por CMMF' antes de generar el proyecto
de Power BI. Cada hallazgo es un ERROR (detiene la generación porque el
reporte saldría mal) o un AVISO (el reporte se genera, pero conviene revisar).

Las filas se reciben ya leídas por generar_pbip.leer_hoja: las fechas de Excel
llegan como texto 'AAAA-MM-DD' y cada fila trae su número de renglón en Excel.
"""

import datetime
import re
from collections import defaultdict

# Columnas que el modelo de Power BI lee de cada hoja.
COLUMNAS_LINEAS = [
    "CANAL", "GRUPO", "MLA", "NOMBRE MLA", "CODIGO 3A", "KAM", "OV", "OC", "LINEA",
    "FECHA PEDIDO", "DIAS", "FECHA CANCELACION OC", "ESTADO OC", "CMMF VIEJO",
    "CODIGO COMERCIAL VIEJO", "DESCR VIEJO", "PZAS BO", "PRECIO NETO", "$ BO", "CUENTA COMO",
    "PZAS PICKING VIEJO", "PICKING ID", "CMMF NUEVO", "CODIGO COMERCIAL NUEVO", "DESCR NUEVO",
    "OV YA TRAE EL NUEVO", "PZAS BO DEL NUEVO EN LA OV", "QUE HACER",
]
COLUMNAS_CMMF = [
    "CMMF VIEJO", "CODIGO COMERCIAL VIEJO", "DESCR VIEJO",
    "CMMF NUEVO", "CODIGO COMERCIAL NUEVO", "DESCR NUEVO",
]

# Celdas que no pueden venir vacías en una línea de BO.
OBLIGATORIAS_LINEAS = [
    "CANAL", "CODIGO 3A", "OV", "OC", "LINEA", "FECHA PEDIDO", "DIAS", "ESTADO OC",
    "CMMF VIEJO", "CMMF NUEVO", "PZAS BO", "PRECIO NETO", "$ BO", "QUE HACER",
]
FECHAS = ["FECHA PEDIDO", "FECHA CANCELACION OC"]
# Cantidades que deben ser números >= 0 (vacío se permite salvo que sea obligatoria).
NO_NEGATIVOS = ["PZAS BO", "PRECIO NETO", "$ BO", "DIAS", "PZAS PICKING VIEJO", "PZAS BO DEL NUEVO EN LA OV"]
ENTEROS = ["PZAS BO", "DIAS", "LINEA", "PZAS PICKING VIEJO", "PZAS BO DEL NUEVO EN LA OV"]

# Mismas reglas que usa la consulta M para clasificar (ver m_fact en generar_pbip.py).
ESTADOS_OC = ("VENCIDA", "VENCE", "VIGENTE")
ACCIONES = ("CAMBIAR AL CMMF NUEVO", "CAMBIAR SOLO EL BO", "REVISAR", "CONFIRMAR")

TOLERANCIA_MONTO = 1.0  # pesos de diferencia aceptados entre $ BO y PZAS BO x PRECIO NETO
AÑO_MIN, AÑO_MAX = 2000, 2100
MAX_EJEMPLOS = 10  # renglones listados por hallazgo


class Resultado:
    def __init__(self):
        self.errores = []
        self.avisos = []

    def error(self, texto, renglones=()):
        self.errores.append(_con_renglones(texto, renglones))

    def aviso(self, texto, renglones=()):
        self.avisos.append(_con_renglones(texto, renglones))

    @property
    def ok(self):
        return not self.errores

    def reporte(self):
        lineas = []
        for titulo, items in (("ERRORES", self.errores), ("AVISOS", self.avisos)):
            if items:
                lineas.append(f"{titulo} ({len(items)}):")
                lineas += [f"  - {t}" for t in items]
        if not lineas:
            lineas.append("Validación OK: sin errores ni avisos.")
        return "\n".join(lineas)


def _con_renglones(texto, renglones):
    renglones = sorted(set(renglones))
    if not renglones:
        return texto
    muestra = ", ".join(str(r) for r in renglones[:MAX_EJEMPLOS])
    extra = f" y {len(renglones) - MAX_EJEMPLOS} más" if len(renglones) > MAX_EJEMPLOS else ""
    return f"{texto} [renglón {muestra}{extra}]"


def _vacio(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _texto(v):
    return "" if v is None else str(v).strip()


def _fecha(v):
    """Devuelve la fecha si el valor es una fecha válida, si no None."""
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v if isinstance(v, datetime.date) else v.date()
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        try:
            return datetime.date.fromisoformat(v.strip())
        except ValueError:
            return None
    return None


def _numero(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    return None


def validar_columnas(hoja, encabezados, requeridas, res):
    faltan = [c for c in requeridas if c not in encabezados]
    if faltan:
        res.error(f"'{hoja}': faltan columnas obligatorias: {', '.join(faltan)}")
    repetidas = sorted({c for c in encabezados if encabezados.count(c) > 1})
    if repetidas:
        res.error(f"'{hoja}': encabezados repetidos: {', '.join(repetidas)}")
    return not faltan


def validar_lineas(encabezados, filas, renglones, res):
    hoja = "Por linea SAP"
    if not validar_columnas(hoja, encabezados, COLUMNAS_LINEAS, res):
        return
    if not filas:
        res.error(f"'{hoja}': no tiene líneas de datos debajo de los encabezados")
        return
    ix = {c: encabezados.index(c) for c in COLUMNAS_LINEAS}

    def val(fila, col):
        i = ix[col]
        return fila[i] if i < len(fila) else None

    vacias = defaultdict(list)
    fechas_malas = defaultdict(list)
    fechas_fuera = defaultdict(list)
    no_numero = defaultdict(list)
    negativos = defaultdict(list)
    no_entero = defaultdict(list)
    monto_dif = []
    estado_raro = defaultdict(list)
    accion_rara = defaultdict(list)
    cancel_vacia = []
    cortes = defaultdict(list)
    llaves = defaultdict(list)
    exactas = defaultdict(list)

    for fila, rn in zip(filas, renglones):
        for col in OBLIGATORIAS_LINEAS:
            if _vacio(val(fila, col)):
                vacias[col].append(rn)

        fechas = {}
        for col in FECHAS:
            v = val(fila, col)
            if _vacio(v):
                continue
            f = _fecha(v)
            if f is None:
                fechas_malas[col].append(rn)
            elif not (AÑO_MIN <= f.year <= AÑO_MAX):
                fechas_fuera[col].append(rn)
            else:
                fechas[col] = f
        if _vacio(val(fila, "FECHA CANCELACION OC")):
            cancel_vacia.append(rn)

        nums = {}
        for col in NO_NEGATIVOS + ["LINEA"]:
            v = val(fila, col)
            if _vacio(v):
                continue
            n = _numero(v)
            if n is None:
                no_numero[col].append(rn)
                continue
            nums[col] = n
            if n < 0:
                negativos[col].append(rn)
            if col in ENTEROS and n != int(n):
                no_entero[col].append(rn)

        if all(c in nums for c in ("PZAS BO", "PRECIO NETO", "$ BO")):
            if abs(nums["PZAS BO"] * nums["PRECIO NETO"] - nums["$ BO"]) > TOLERANCIA_MONTO:
                monto_dif.append(rn)

        estado = _texto(val(fila, "ESTADO OC")).upper()
        if estado and not estado.startswith(ESTADOS_OC):
            estado_raro[estado].append(rn)
        accion = _texto(val(fila, "QUE HACER")).upper()
        if accion and not accion.startswith(ACCIONES):
            accion_rara[accion].append(rn)

        if "FECHA PEDIDO" in fechas and "DIAS" in nums and nums["DIAS"] >= 0:
            corte = fechas["FECHA PEDIDO"] + datetime.timedelta(days=int(nums["DIAS"]))
            cortes[corte].append(rn)

        ov, linea = _texto(val(fila, "OV")), _texto(val(fila, "LINEA"))
        if ov and linea:
            llaves[(ov, linea)].append(rn)
        exactas[tuple(_texto(v) for v in fila)].append(rn)

    # --- Errores: el reporte saldría incompleto o con cifras equivocadas ---
    for col, rs in vacias.items():
        consecuencia = " (Power BI descarta la línea completa)" if col == "$ BO" else ""
        res.error(f"'{hoja}': {len(rs)} línea(s) sin {col}{consecuencia}", rs)
    for col, rs in fechas_malas.items():
        res.error(f"'{hoja}': {len(rs)} línea(s) con {col} que no es fecha válida "
                  "(texto o número en lugar de fecha de Excel)", rs)
    for col, rs in fechas_fuera.items():
        res.error(f"'{hoja}': {len(rs)} línea(s) con {col} fuera de rango ({AÑO_MIN}-{AÑO_MAX})", rs)
    for col, rs in no_numero.items():
        res.error(f"'{hoja}': {len(rs)} línea(s) con {col} que no es número", rs)
    for col, rs in negativos.items():
        res.error(f"'{hoja}': {len(rs)} línea(s) con {col} negativo", rs)
    for col, rs in no_entero.items():
        res.error(f"'{hoja}': {len(rs)} línea(s) con {col} con decimales (debe ser entero)", rs)

    exactas_dup = [rs for rs in exactas.values() if len(rs) > 1]
    for rs in exactas_dup:
        res.error(f"'{hoja}': fila duplicada exacta ({len(rs)} veces); el BO se contaría doble", rs)
    filas_exactas = {r for rs in exactas_dup for r in rs}
    for (ov, linea), rs in llaves.items():
        if len(rs) > 1 and not set(rs) <= filas_exactas:
            res.error(f"'{hoja}': OV {ov} línea {linea} aparece {len(rs)} veces con datos distintos", rs)

    # --- Avisos: el reporte se genera, pero algo no cuadra ---
    if monto_dif:
        res.aviso(f"'{hoja}': {len(monto_dif)} línea(s) donde $ BO no cuadra con PZAS BO × PRECIO NETO "
                  f"(diferencia > ${TOLERANCIA_MONTO:,.0f})", monto_dif)
    for estado, rs in estado_raro.items():
        res.aviso(f"'{hoja}': ESTADO OC '{estado}' no reconocido; saldrá como 'Sin estado'", rs)
    for accion, rs in accion_rara.items():
        res.aviso(f"'{hoja}': QUE HACER '{accion}' no reconocido; saldrá como 'Otra acción'", rs)
    if cancel_vacia:
        res.aviso(f"'{hoja}': {len(cancel_vacia)} línea(s) sin FECHA CANCELACION OC "
                  "(no se calculan días para cancelar)", cancel_vacia)
    if len(cortes) > 1:
        principal = max(cortes, key=lambda k: len(cortes[k]))
        otras = [r for k, rs in cortes.items() if k != principal for r in rs]
        res.aviso(f"'{hoja}': la fecha de corte (FECHA PEDIDO + DIAS) no es la misma en todas las líneas; "
                  f"la mayoría da {principal:%d-%m-%Y}", otras)


def validar_cmmf(encabezados, filas, renglones, res, cmmf_lineas=()):
    hoja = "Por CMMF"
    if not validar_columnas(hoja, encabezados, COLUMNAS_CMMF, res):
        return
    if not filas:
        res.error(f"'{hoja}': no tiene CMMF debajo de los encabezados")
        return
    iv, inu = encabezados.index("CMMF VIEJO"), encabezados.index("CMMF NUEVO")
    nuevos = defaultdict(lambda: defaultdict(list))
    sin_nuevo = []
    for fila, rn in zip(filas, renglones):
        viejo = _texto(fila[iv])
        nuevo = _texto(fila[inu]) if inu < len(fila) else ""
        if not nuevo:
            sin_nuevo.append(rn)
        nuevos[viejo][nuevo].append(rn)

    for viejo, por_nuevo in nuevos.items():
        rs = [r for lst in por_nuevo.values() for r in lst]
        if len(por_nuevo) > 1:
            res.error(f"'{hoja}': CMMF viejo {viejo} tiene {len(por_nuevo)} CMMF nuevos distintos "
                      f"({', '.join(sorted(n or '(vacío)' for n in por_nuevo))})", rs)
        elif len(rs) > 1:
            res.aviso(f"'{hoja}': CMMF viejo {viejo} repetido {len(rs)} veces; se usa solo el primero", rs)
    if sin_nuevo:
        res.aviso(f"'{hoja}': {len(sin_nuevo)} CMMF viejo(s) sin CMMF NUEVO", sin_nuevo)

    faltan = sorted({c for c in cmmf_lineas if c} - set(nuevos))
    if faltan:
        res.aviso(f"'{hoja}': CMMF viejos con BO que no están en la lista de productos "
                  f"(no se ligarán a la tabla de productos): {', '.join(faltan)}")


def validar(lineas, cmmf):
    """lineas y cmmf son tuplas (encabezados, filas, renglones_excel)."""
    res = Resultado()
    validar_lineas(*lineas, res)
    enc, filas, _ = lineas
    cmmf_lineas = []
    if "CMMF VIEJO" in enc:
        i = enc.index("CMMF VIEJO")
        cmmf_lineas = [_texto(f[i]) for f in filas if i < len(f)]
    validar_cmmf(*cmmf, res, cmmf_lineas=cmmf_lineas)
    return res
