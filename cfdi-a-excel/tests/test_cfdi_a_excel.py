"""Pruebas de cfdi_a_excel.py. Ejecutar desde la carpeta cfdi-a-excel:

    python -m unittest discover -s tests -v
"""

import shutil
import sys
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cfdi_a_excel as c  # noqa: E402

EJEMPLOS = Path(__file__).resolve().parent.parent / "ejemplos"
XML = EJEMPLOS / "xml"


def leer(nombre):
    return c.leer_cfdi((XML / nombre).read_bytes(), nombre)


class TestLectura(unittest.TestCase):
    def test_cfdi_40(self):
        f = leer("factura_A1001.xml")
        self.assertEqual(f["uuid"], "6F1C2A4B-8D3E-4F5A-9B7C-1D2E3F4A5B6C")
        self.assertEqual((f["serie"], f["folio"], f["version"]), ("A", "1001", "4.0"))
        self.assertEqual(f["rfc_emisor"], "EKU9003173C9")
        self.assertEqual(f["subtotal"], Decimal("1000.00"))
        # El IVA se toma del nodo general, no se suma el de cada concepto
        self.assertEqual(f["iva_trasladado"], Decimal("160.00"))
        self.assertEqual(f["total"], Decimal("1160.00"))
        self.assertEqual(f["forma_pago"], "03 - Transferencia")
        self.assertEqual(f["num_conceptos"], 2)
        self.assertEqual(f["obs"], [])

    def test_cfdi_33(self):
        f = leer("factura_B55_cfdi33.xml")
        self.assertEqual((f["version"], f["serie"], f["folio"]), ("3.3", "B", "55"))
        self.assertEqual(f["total"], Decimal("580.00"))
        self.assertEqual(f["obs"], [])

    def test_retenciones(self):
        f = leer("factura_A1002_honorarios.xml")
        self.assertEqual(f["isr_retenido"], Decimal("1000.00"))
        self.assertEqual(f["iva_retenido"], Decimal("1066.67"))
        self.assertEqual(f["metodo_pago"], "PPD - Pago en parcialidades o diferido")
        self.assertEqual(f["obs"], [])

    def test_complemento_de_pago(self):
        f = leer("pago_P20.xml")
        self.assertEqual(f["tipo"], "P - Pago")
        self.assertEqual(f["monto_pagos"], Decimal("9533.33"))
        self.assertEqual(f["docs_pagados"], ["A2B3C4D5-E6F7-4890-ABCD-EF0123456789"])

    def test_total_que_no_cuadra(self):
        f = leer("factura_C7_total_mal.xml")
        self.assertEqual(len(f["obs"]), 1)
        self.assertIn("no cuadra", f["obs"][0])

    def test_no_es_cfdi(self):
        with self.assertRaisesRegex(ValueError, "No es un CFDI"):
            leer("no_es_cfdi.xml")

    def test_xml_danado(self):
        with self.assertRaisesRegex(ValueError, "dañado"):
            c.leer_cfdi(b"<cfdi:Comprobante Version='4.0'", "roto.xml")

    def test_xml_con_bom_y_acentos_en_ansi(self):
        contenido = (XML / "factura_B55_cfdi33.xml").read_text(encoding="utf-8").encode("cp1252")
        f = c.leer_cfdi(b"\xef\xbb\xbf" + contenido, "ansi.xml")
        self.assertEqual(f["nombre_receptor"], "UNIVERSIDAD ROBOTICA ESPAÑOLA")


class TestCarpeta(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_zip_y_uuid_repetido(self):
        shutil.copy(XML / "factura_A1001.xml", self.tmp)
        with zipfile.ZipFile(self.tmp / "correo.zip", "w") as zf:
            zf.write(XML / "factura_A1001.xml", "copia/factura_A1001.xml")
            zf.writestr("factura.pdf", b"%PDF")
        facturas, errores = c.procesar_carpeta(self.tmp)
        self.assertEqual(errores, [])
        self.assertEqual(len(facturas), 2)
        for f in facturas:
            self.assertIn("UUID repetido", f["observaciones"])

    def test_zip_danado(self):
        (self.tmp / "malo.zip").write_bytes(b"esto no es un zip")
        facturas, errores = c.procesar_carpeta(self.tmp)
        self.assertEqual(facturas, [])
        self.assertEqual(errores[0][0], "malo.zip")


class TestComparacion(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_excel_de_ejemplo(self):
        facturas, _ = c.procesar_carpeta(XML)
        control = c.leer_control(EJEMPLOS / "control_ejemplo.xlsx")
        self.assertEqual(control["hoja"], "Octubre")
        self.assertEqual(control["fila_encabezados"], 3)
        self.assertEqual(control["columnas"], {"uuid": "Folio Fiscal", "folio": "No. Factura",
                                               "rfc_emisor": "RFC Proveedor", "total": "Importe Total"})
        # La fila de TOTAL no cuenta como factura
        self.assertEqual(len(control["registros"]), 5)

        estados = {r["folio"]: r["estado"] for r in c.comparar(facturas, control)}
        self.assertEqual(estados, {
            "A1001": c.OK,                    # UUID en minúsculas en el Excel
            "B55": c.OK,
            "A1002": c.CON_DIFERENCIAS,       # 9,533.00 en el Excel vs 9,533.33
            "C7": c.REVISAR_XML,              # se empareja con "C-0007" por folio; el XML no cuadra
            "P20": c.NO_ESTA_EN_EXCEL,
            "A1003": c.FALTA_XML,
        })

    def test_columnas_indicadas_a_mano_y_folio_numerico(self):
        libro = Workbook()
        hoja = libro.active
        hoja.append(["Documento", "Monto a pagar", "Proveedor RFC"])
        hoja.append([1001, "$1,160.00", "EKU9003173C9"])
        hoja.append([55, 600, "IIA040805DZ4"])
        ruta = self.tmp / "control.xlsx"
        libro.save(ruta)

        with self.assertRaisesRegex(ValueError, "columna"):
            c.leer_control(ruta)  # sin ayuda no reconoce los encabezados
        control = c.leer_control(ruta, manual={"folio": "Documento", "total": "Monto a pagar",
                                               "rfc": "Proveedor RFC"})
        facturas = [leer("factura_A1001.xml"), leer("factura_B55_cfdi33.xml")]
        resultados = {r["folio"]: r for r in c.comparar(facturas, control)}
        self.assertEqual(resultados["A1001"]["estado"], c.OK)
        self.assertEqual(resultados["B55"]["estado"], c.CON_DIFERENCIAS)
        self.assertIn("Total", resultados["B55"]["diferencias"])

    def test_mismo_folio_de_dos_proveedores(self):
        libro = Workbook()
        hoja = libro.active
        hoja.append(["Folio", "RFC", "Total"])
        hoja.append(["7", "EKU9003173C9", 999])
        hoja.append(["7", "IIA040805DZ4", 120])
        ruta = self.tmp / "control.xlsx"
        libro.save(ruta)
        control = c.leer_control(ruta)
        resultado = c.comparar([leer("factura_C7_total_mal.xml")], control)
        emparejado = next(r for r in resultado if r["archivo"])
        self.assertEqual(emparejado["fila"], 3)  # el renglón con el mismo RFC


UUID_A1001 = "6F1C2A4B-8D3E-4F5A-9B7C-1D2E3F4A5B6C"


def a1001(reemplazos=(), archivo="a1001.xml"):
    """Lee factura_A1001.xml aplicando cambios de texto (para simular XML con datos raros)."""
    contenido = (XML / "factura_A1001.xml").read_bytes()
    for viejo, nuevo in reemplazos:
        assert viejo.encode() in contenido, viejo
        contenido = contenido.replace(viejo.encode(), nuevo.encode())
    return c.leer_cfdi(contenido, archivo)


class _ConExcel(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def control(self, filas, encabezados=("UUID", "Folio", "Total")):
        libro = Workbook()
        hoja = libro.active
        hoja.append(list(encabezados))
        for fila in filas:
            hoja.append(list(fila))
        ruta = self.tmp / f"control{len(list(self.tmp.iterdir()))}.xlsx"
        libro.save(ruta)
        return c.leer_control(ruta)

    def comparar(self, facturas, filas, **kw):
        return c.comparar(facturas, self.control(filas, **kw))


class TestDatosFaltantes(_ConExcel):
    def test_total_vacio_en_excel(self):
        for vacio in (None, "", "-", "   "):
            with self.subTest(vacio=vacio):
                [r] = self.comparar([a1001()], [(UUID_A1001, "A1001", vacio)])
                self.assertEqual(r["estado"], c.CON_DIFERENCIAS)
                self.assertIn("Excel (vacío)", r["diferencias"])

    def test_iva_vacio_en_excel_y_cero_en_xml_no_es_diferencia(self):
        f = a1001([('TotalImpuestosTrasladados="160.00"', 'TotalImpuestosTrasladados="0.00"'),
                   ('Base="1000.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="160.00"',
                    'Base="1000.00" Impuesto="002" TipoFactor="Exento"'),
                   ('Total="1160.00"', 'Total="1000.00"')])
        [r] = self.comparar([f], [(UUID_A1001, "", 1000)], encabezados=("UUID", "IVA", "Total"))
        self.assertEqual(r["estado"], c.OK)

    def test_xml_sin_total(self):
        f = a1001([(' Total="1160.00"', "")])
        self.assertIn("Falta el Total", f["observaciones"])
        [r] = self.comparar([f], [(UUID_A1001, "A1001", 1160)])
        self.assertEqual(r["estado"], c.CON_DIFERENCIAS)
        self.assertIn("XML (sin dato)", r["diferencias"])

    def test_xml_con_total_no_numerico(self):
        f = a1001([('Total="1160.00"', 'Total="mil"')])
        self.assertIn("Falta el Total", f["observaciones"])

    def test_xml_sin_timbre(self):
        f = a1001([('UUID="6F1C2A4B-8D3E-4F5A-9B7C-1D2E3F4A5B6C"', 'UUID=""')])
        self.assertIn("Sin timbre", f["observaciones"])
        # Sin UUID se empareja por folio y se avisa que el UUID no coincide
        [r] = self.comparar([f], [(UUID_A1001, "A1001", 1160)])
        self.assertEqual(r["estado"], c.CON_DIFERENCIAS)
        self.assertIn("(sin UUID)", r["diferencias"])

    def test_renglon_sin_uuid_ni_folio_se_ignora(self):
        control = self.control([(None, None, 1160), (UUID_A1001, None, 1160)])
        self.assertEqual([r["fila"] for r in control["registros"]], [3])

    def test_excel_sin_uuid_empareja_por_folio(self):
        [r] = self.comparar([a1001()], [(None, "A-0001001", 1160)])
        self.assertEqual((r["estado"], r["fila"]), (c.OK, 2))

    def test_factura_que_falta_y_xml_que_sobra(self):
        resultados = self.comparar([a1001()], [("11111111-2222-3333-4444-555555555555", "Z9", 50)])
        self.assertEqual(sorted(r["estado"] for r in resultados), sorted([c.NO_ESTA_EN_EXCEL, c.FALTA_XML]))


class TestCentavos(_ConExcel):
    def estado(self, total_excel):
        [r] = self.comparar([a1001()], [(UUID_A1001, "A1001", total_excel)])
        return r["estado"], r["diferencias"]

    def test_un_centavo_se_tolera(self):
        for valor in (1160.01, 1159.99, "$1,160.01", "1,159.99", Decimal("1160.01")):
            with self.subTest(valor=valor):
                self.assertEqual(self.estado(valor), (c.OK, ""))

    def test_dos_centavos_ya_es_diferencia(self):
        for valor in (1160.02, 1159.98, "$1,160.02"):
            with self.subTest(valor=valor):
                estado, dif = self.estado(valor)
                self.assertEqual(estado, c.CON_DIFERENCIAS)
                self.assertIn("dif.", dif)

    def test_mensaje_con_signo_de_la_diferencia(self):
        self.assertEqual(self.estado(1159.98)[1], "Total: XML 1,160.00 / Excel 1,159.98 (dif. 0.02)")

    def test_ruido_de_punto_flotante_de_formulas(self):
        # =1000*1.16 en Excel puede guardar 1159.9999999999998
        self.assertEqual(self.estado(1000 * 1.16)[0], c.OK)
        self.assertEqual(self.estado(0.1 + 0.2 + 1159.7)[0], c.OK)

    def test_negativo_en_formato_contable(self):
        self.assertEqual(c._num_excel("(1,160.00)"), Decimal("-1160.00"))
        self.assertEqual(c._num_excel("-1,160.00"), Decimal("-1160.00"))
        self.assertEqual(self.estado("(1,160.00)")[0], c.CON_DIFERENCIAS)

    def test_total_del_xml_que_no_cuadra_por_centavos(self):
        # Un centavo de redondeo en el XML se tolera; dos centavos se marcan
        uno = a1001([('Total="1160.00"', 'Total="1160.01"')])
        dos = a1001([('Total="1160.00"', 'Total="1160.02"')])
        self.assertEqual(uno["obs"], [])
        self.assertIn("no cuadra", dos["observaciones"])

    def test_tres_decimales_en_xml(self):
        f = a1001([('Total="1160.00"', 'Total="1160.005"')])
        [r] = self.comparar([f], [(UUID_A1001, "A1001", 1160.01)])
        self.assertEqual(r["estado"], c.OK)


class TestUuidDuplicados(_ConExcel):
    def test_mismo_xml_dos_veces_en_la_carpeta(self):
        shutil.copy(XML / "factura_A1001.xml", self.tmp / "uno.xml")
        shutil.copy(XML / "factura_A1001.xml", self.tmp / "dos.xml")
        facturas, _ = c.procesar_carpeta(self.tmp)
        resultados = self.comparar(facturas, [(UUID_A1001, "A1001", 1160)])
        # Las dos copias se emparejan con la fila 2; ninguna sale como "No está en tu Excel"
        self.assertEqual(len(resultados), 2)
        self.assertEqual({r["fila"] for r in resultados}, {2})
        self.assertNotIn(c.NO_ESTA_EN_EXCEL, [r["estado"] for r in resultados])
        self.assertTrue(all("UUID repetido" in r["obs_xml"] for r in resultados))
        self.assertTrue(any("XML duplicado" in r["diferencias"] for r in resultados))

    def test_uuid_repetido_en_excel(self):
        [r] = self.comparar([a1001()], [(UUID_A1001, "A1001", 1160), (UUID_A1001.lower(), "A1001", 1160),
                                        (UUID_A1001.replace("-", ""), "", 1160)])
        self.assertEqual(r["estado"], c.CON_DIFERENCIAS)
        self.assertIn("Aparece 3 veces en tu Excel (filas 2, 3, 4)", r["diferencias"])

    def test_uuid_de_otra_factura_con_el_mismo_folio(self):
        [r] = self.comparar([a1001()], [("AAAAAAAA-0000-0000-0000-000000000000", "A1001", 1160)])
        self.assertEqual(r["estado"], c.CON_DIFERENCIAS)
        self.assertIn("UUID: XML", r["diferencias"])


class TestReporte(unittest.TestCase):
    def test_genera_excel(self):
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp) / "reporte.xlsx"
            c.main([str(XML), "--comparar", str(EJEMPLOS / "control_ejemplo.xlsx"), "-o", str(salida)])
            libro = load_workbook(salida)
            self.assertEqual(libro.sheetnames, ["Resumen", "Comparación", "Facturas", "Conceptos", "Errores"])
            self.assertEqual(libro["Facturas"].max_row, 6)
            self.assertEqual(libro["Comparación"]["A2"].value, c.CON_DIFERENCIAS)


if __name__ == "__main__":
    unittest.main()
