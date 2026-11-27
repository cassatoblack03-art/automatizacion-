#!/usr/bin/env python3
"""Calcula una estimación de obra pública a partir de un archivo JSON.

Uso:
    python3 calcula_estimacion.py estimacion.json            # reporte en Markdown
    python3 calcula_estimacion.py estimacion.json --json     # resultado en JSON

Todo el cálculo se hace aquí (no a mano ni "de cabeza"), con Decimal y
redondeo ROUND_HALF_UP, igual que la función REDONDEAR de Excel.
Ver ejemplos/estimacion_ejemplo.json para el formato de entrada.
"""
import json
import sys
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

D = Decimal
CERO = D("0")
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun",
         "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def dec(x, campo="valor"):
    if x is None or x == "":
        return None
    try:
        return D(str(x))
    except Exception:
        raise ValueError(f"{campo}: '{x}' no es un número")


def r2(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def fecha(s):
    return date.fromisoformat(s)


def fmt_fecha(d):
    return f"{d.day:02d}/{MESES[d.month - 1]}/{d.year}"


def fmt_m(x):
    s = f"{abs(x):,.2f}"
    return f"(${s})" if x < 0 else f"${s}"


def parcial(fila, n, clave):
    """Devuelve el parcial de una fila del número generador."""
    tipo = fila.get("tipo", "prisma")
    donde = f"{clave} fila {n}"
    f_dado = dec(fila.get("factor"), donde + " factor")
    f = D("1") if f_dado is None else f_dado

    if tipo == "prisma":  # volumen, área o longitud: L x A x H x factor (solo factor = conteo de piezas)
        dims = [dec(fila.get(k), f"{donde} {k}") for k in ("largo", "ancho", "alto")]
        if all(d is None for d in dims) and f_dado is None:
            raise ValueError(f"{donde}: fila sin medidas ni factor (una fila vacía contaría como 1)")
        v = D("1")
        for d in dims:
            v *= D("1") if d is None else d
        return v * f
    if tipo == "trapecio":  # (B + b) / 2 x h x largo x factor
        B, b, h = (dec(fila.get(k), f"{donde} {k}") for k in ("base_mayor", "base_menor", "altura"))
        L = dec(fila.get("largo"), donde + " largo")
        if None in (B, b, h):
            raise ValueError(f"{donde}: trapecio requiere base_mayor, base_menor y altura")
        return (B + b) / 2 * h * (D("1") if L is None else L) * f
    if tipo == "areas_medias":  # terracerías: (A1 + A2) / 2 x distancia entre estaciones
        a1, a2, dist = (dec(fila.get(k), f"{donde} {k}") for k in ("area_1", "area_2", "distancia"))
        if None in (a1, a2, dist):
            raise ValueError(f"{donde}: áreas medias requiere area_1, area_2 y distancia")
        return (a1 + a2) / 2 * dist * f
    if tipo == "directo":  # piezas, lotes o cantidades ya medidas
        c = dec(fila.get("cantidad"), donde + " cantidad")
        if c is None:
            raise ValueError(f"{donde}: tipo directo requiere cantidad")
        return c * f
    raise ValueError(f"{donde}: tipo '{tipo}' desconocido")


def calcula(data):
    errores, avisos = [], []
    c = data["contrato"]
    e = data["estimacion"]
    iva_pct = dec(c.get("pct_iva", "0.16"))
    ant_pct = dec(c.get("pct_anticipo", "0"))
    gar_pct = dec(c.get("pct_retencion_garantia", "0"))
    millar = dec(c.get("pct_5_al_millar", "0.005"))
    otras = c.get("otras_retenciones", [])
    anticipo_con_iva = c.get("anticipo_pagado_con_iva", True)

    inicio, fin = fecha(e["inicio"]), fecha(e["fin"])
    ini_obra = fecha(c["fecha_inicio"])
    plazo = int(c["plazo_dias"])
    if fin < inicio:
        errores.append("La fecha fin del período es anterior a la de inicio.")
    if (fin - inicio).days + 1 > 31:
        avisos.append("El período pasa de un mes; la LOPSRM pide estimaciones con periodicidad no mayor a un mes.")
    if inicio < ini_obra:
        errores.append("El período empieza antes del inicio de la obra.")
    if e["numero"] != data.get("estimacion_anterior", {}).get("numero", 0) + 1:
        errores.append("Numeración no consecutiva respecto a la estimación anterior.")

    catalogo = {k["clave"]: k for k in data["catalogo"]}
    filas = []
    importe = CERO
    acum_ant_total = CERO
    for clave in data.get("generadores", {}):
        if clave not in catalogo:
            errores.append(f"{clave}: no está en el catálogo. Concepto extraordinario: requiere PU autorizado (art. 59 LOPSRM).")
            continue
    for k in data["catalogo"]:
        clave = k["clave"]
        pu = dec(k["pu"], clave + " pu")
        cant_contrato = dec(k["cant_contrato"], clave + " cant_contrato")
        cant_ant = dec(data.get("acumulado_anterior", {}).get(clave, 0))
        cant_per = CERO
        for n, fila in enumerate(data.get("generadores", {}).get(clave, []), 1):
            try:
                cant_per += parcial(fila, n, clave)
            except ValueError as ex:
                errores.append(str(ex))
        cant_per = r2(cant_per)
        cant_acum = cant_ant + cant_per
        imp_per = r2(cant_per * pu)
        importe += imp_per
        acum_ant_total += r2(cant_ant * pu)
        pct = (cant_acum / cant_contrato) if cant_contrato else CERO
        if cant_per < 0:
            avisos.append(f"{clave}: cantidad del período negativa ({cant_per}); revisar descuentos.")
        if cant_acum > cant_contrato:
            avisos.append(f"{clave}: acumulado {cant_acum} supera lo contratado {cant_contrato} "
                          "(excedente: necesita autorización o convenio, art. 59 LOPSRM).")
        filas.append(dict(clave=clave, descripcion=k.get("descripcion", ""), unidad=k["unidad"],
                          cant_contrato=cant_contrato, pu=pu, cant_anterior=cant_ant,
                          cant_periodo=cant_per, importe_periodo=imp_per,
                          cant_acumulada=cant_acum, importe_acumulado=r2(cant_acum * pu),
                          pct_avance=pct))

    monto = dec(c["monto_sin_iva"])
    suma_cat = sum(r2(dec(k["cant_contrato"]) * dec(k["pu"])) for k in data["catalogo"])
    if abs(suma_cat - monto) > D("0.05"):
        avisos.append(f"El catálogo suma {fmt_m(suma_cat)} y el monto contratado es {fmt_m(monto)}.")

    # Anticipo: proporcional al % otorgado, sin pasar del saldo; en la estimación final se liquida el saldo (art. 143 RLOPSRM).
    anticipo = r2(monto * ant_pct)
    amort_ant = dec(data.get("estimacion_anterior", {}).get("anticipo_amortizado", 0))
    saldo = anticipo - amort_ant
    amort = min(r2(importe * ant_pct), saldo)
    if e.get("es_final"):
        amort = saldo
    amort = max(amort, CERO)

    if anticipo_con_iva:
        # El anticipo ya se facturó con IVA: el IVA de la estimación va sobre lo que queda tras amortizar.
        base_iva = importe - amort
    else:
        base_iva = importe
    iva = r2(base_iva * iva_pct)
    total_factura = base_iva + iva

    retenciones = []
    if millar:
        retenciones.append(("Derecho 5 al millar (art. 191 LFD)", r2(importe * millar)))
    if gar_pct:
        retenciones.append((f"Retención de garantía pactada ({gar_pct * 100:.2f}%)", r2(importe * gar_pct)))
    for o in otras:
        retenciones.append((o["nombre"], r2(importe * dec(o["pct"]))))
    for o in data["estimacion"].get("retenciones_fijas", []):  # p.ej. retención por atraso, art. 46 Bis
        retenciones.append((o["nombre"], r2(dec(o["importe"]))))

    neto = total_factura - sum(x for _, x in retenciones)
    if not anticipo_con_iva:
        neto -= amort

    dias_ant = max(0, (inicio - ini_obra).days)
    dias_per = (fin - inicio).days + 1
    if (fin - ini_obra).days + 1 > plazo:
        avisos.append("El período rebasa el plazo contractual: revisar convenio de ampliación o penas.")
    acum_total = acum_ant_total + importe

    return dict(
        errores=errores, avisos=avisos, conceptos=filas,
        resumen=dict(importe_periodo=importe, amortizacion_anticipo=amort,
                     anticipo_con_iva=anticipo_con_iva, base_iva=base_iva, iva=iva,
                     total_factura=total_factura, retenciones=retenciones, neto_a_pagar=neto,
                     anticipo_otorgado=anticipo, anticipo_saldo_despues=saldo - amort),
        avance=dict(monto_contrato=monto, acum_anterior=acum_ant_total, periodo=importe,
                    acum_total=acum_total, pct_financiero=(acum_total / monto) if monto else CERO,
                    plazo=plazo, dias_anteriores=dias_ant, dias_periodo=dias_per,
                    pct_tiempo=D(dias_ant + dias_per) / plazo),
        encabezado=dict(numero=e["numero"], periodo=f"{fmt_fecha(inicio)} al {fmt_fecha(fin)}",
                        obra=c.get("obra", ""), contrato=c.get("numero_contrato", "")),
    )


def reporte(res):
    h, s, a = res["encabezado"], res["resumen"], res["avance"]
    out = [f"# Estimación N° {h['numero']} — {h['periodo']}", f"Obra: {h['obra']} | Contrato: {h['contrato']}", ""]
    if res["errores"]:
        out += ["## ⛔ Errores (corregir antes de entregar)"] + [f"- {x}" for x in res["errores"]] + [""]
    if res["avisos"]:
        out += ["## ⚠️ Avisos"] + [f"- {x}" for x in res["avisos"]] + [""]
    out += ["## Conceptos", "| Clave | Unidad | Cant. contrato | P.U. | Cant. anterior | Cant. período | Importe período | Cant. acumulada | % avance |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for f in res["conceptos"]:
        out.append(f"| {f['clave']} | {f['unidad']} | {f['cant_contrato']:,.2f} | {fmt_m(f['pu'])} | {f['cant_anterior']:,.2f} | "
                   f"{f['cant_periodo']:,.2f} | {fmt_m(f['importe_periodo'])} | {f['cant_acumulada']:,.2f} | {f['pct_avance'] * 100:.2f}% |")
    out += ["", "## Resumen financiero", "| Concepto | Importe |", "|---|---:|",
            f"| Importe del período (sin IVA) | {fmt_m(s['importe_periodo'])} |"]
    if s["anticipo_con_iva"]:
        out += [f"| Amortización de anticipo | {fmt_m(-s['amortizacion_anticipo'])} |",
                f"| Subtotal | {fmt_m(s['base_iva'])} |"]
    out += [f"| IVA | {fmt_m(s['iva'])} |", f"| **Total estimación** | **{fmt_m(s['total_factura'])}** |"]
    if not s["anticipo_con_iva"]:
        out.append(f"| Amortización de anticipo (sin IVA) | {fmt_m(-s['amortizacion_anticipo'])} |")
    out += [f"| {n} | {fmt_m(-x)} |" for n, x in s["retenciones"]]
    out += [f"| **NETO A PAGAR** | **{fmt_m(s['neto_a_pagar'])}** |", "",
            f"Anticipo otorgado {fmt_m(s['anticipo_otorgado'])}; saldo por amortizar después de esta estimación {fmt_m(s['anticipo_saldo_despues'])}.",
            "", "## Avance físico-financiero", "| | Contrato | Acum. anterior | Período | Acum. total | % |", "|---|---:|---:|---:|---:|---:|",
            f"| Monto | {fmt_m(a['monto_contrato'])} | {fmt_m(a['acum_anterior'])} | {fmt_m(a['periodo'])} | {fmt_m(a['acum_total'])} | {a['pct_financiero'] * 100:.2f}% |",
            f"| Tiempo (días) | {a['plazo']} | {a['dias_anteriores']} | {a['dias_periodo']} | {a['dias_anteriores'] + a['dias_periodo']} | {a['pct_tiempo'] * 100:.2f}% |"]
    return "\n".join(out)


def a_json(x):
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, dict):
        return {k: a_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [a_json(v) for v in x]
    return x


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    with open(sys.argv[1], encoding="utf-8") as fh:
        resultado = calcula(json.load(fh))
    if "--json" in sys.argv:
        print(json.dumps(a_json(resultado), ensure_ascii=False, indent=2))
    else:
        print(reporte(resultado))
    sys.exit(1 if resultado["errores"] else 0)
