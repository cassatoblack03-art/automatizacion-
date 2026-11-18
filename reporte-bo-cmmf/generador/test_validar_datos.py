"""Pruebas de validar_datos.py. Correr con:  python -m unittest test_validar_datos"""

import unittest

from validar_datos import COLUMNAS_CMMF, COLUMNAS_LINEAS, validar


def linea(**cambios):
    base = {
        "CANAL": "AUTOSERVICIOS", "GRUPO": "WALMART", "MLA": "W9000040", "NOMBRE MLA": "WAL-MART",
        "CODIGO 3A": "38200002 · WAL MART", "KAM": "MARIANA RAMIREZ", "OV": 204652, "OC": "1727966247",
        "LINEA": 1, "FECHA PEDIDO": "2026-10-13", "DIAS": 15, "FECHA CANCELACION OC": "2026-10-17",
        "ESTADO OC": "VENCIDA", "CMMF VIEJO": "1830009390", "CODIGO COMERCIAL VIEJO": "FV2C80U0",
        "DESCR VIEJO": "Plancha", "PZAS BO": 10, "PRECIO NETO": 512.8, "$ BO": 5128.0,
        "CUENTA COMO": "BO DEL MES", "PZAS PICKING VIEJO": 0, "PICKING ID": None,
        "CMMF NUEVO": "1830010001", "CODIGO COMERCIAL NUEVO": "FV2C80X0", "DESCR NUEVO": "Plancha VT",
        "OV YA TRAE EL NUEVO": "NO", "PZAS BO DEL NUEVO EN LA OV": 0, "QUE HACER": "CAMBIAR AL CMMF NUEVO",
    }
    base.update(cambios)
    return [base[c] for c in COLUMNAS_LINEAS]


CMMF_OK = (COLUMNAS_CMMF, [["1830009390", "FV2C80U0", "Plancha", "1830010001", "FV2C80X0", "Plancha VT"]], [2])


def correr(filas, cmmf=CMMF_OK, columnas=COLUMNAS_LINEAS):
    return validar((columnas, filas, list(range(4, 4 + len(filas)))), cmmf)


class PruebasValidacion(unittest.TestCase):
    def test_datos_limpios(self):
        r = correr([linea(), linea(OV=204653)])
        self.assertEqual(r.errores, [])
        self.assertEqual(r.avisos, [])

    def test_columna_faltante(self):
        cols = [c for c in COLUMNAS_LINEAS if c != "KAM"]
        fila = [v for c, v in zip(COLUMNAS_LINEAS, linea()) if c != "KAM"]
        r = correr([fila], columnas=cols)
        self.assertIn("faltan columnas obligatorias: KAM", r.errores[0])

    def test_obligatoria_vacia(self):
        r = correr([linea(**{"$ BO": None})])
        self.assertTrue(any("sin $ BO" in e and "renglón 4" in e for e in r.errores))

    def test_fecha_invalida(self):
        r = correr([linea(**{"FECHA PEDIDO": "13/10/2026"})])
        self.assertTrue(any("FECHA PEDIDO que no es fecha válida" in e for e in r.errores))

    def test_fecha_fuera_de_rango(self):
        r = correr([linea(**{"FECHA CANCELACION OC": "1900-01-01"})])
        self.assertTrue(any("fuera de rango" in e for e in r.errores))

    def test_negativo(self):
        r = correr([linea(**{"PZAS BO": -10, "$ BO": -5128.0})])
        self.assertTrue(any("PZAS BO negativo" in e for e in r.errores))
        self.assertTrue(any("$ BO negativo" in e for e in r.errores))

    def test_texto_en_cantidad(self):
        r = correr([linea(**{"PZAS BO": "diez"})])
        self.assertTrue(any("PZAS BO que no es número" in e for e in r.errores))

    def test_duplicado_exacto(self):
        r = correr([linea(), linea()])
        self.assertTrue(any("duplicada exacta" in e and "renglón 4, 5" in e for e in r.errores))

    def test_misma_ov_linea_distinta(self):
        r = correr([linea(), linea(**{"PZAS BO": 20, "$ BO": 10256.0})])
        self.assertTrue(any("OV 204652 línea 1 aparece 2 veces" in e for e in r.errores))

    def test_monto_no_cuadra(self):
        r = correr([linea(**{"$ BO": 9999.0})])
        self.assertEqual(r.errores, [])
        self.assertTrue(any("no cuadra" in a for a in r.avisos))

    def test_estado_y_accion_desconocidos(self):
        r = correr([linea(**{"ESTADO OC": "CANCELADA", "QUE HACER": "ESPERAR"})])
        self.assertTrue(any("'CANCELADA' no reconocido" in a for a in r.avisos))
        self.assertTrue(any("'ESPERAR' no reconocido" in a for a in r.avisos))

    def test_fecha_corte_distinta(self):
        r = correr([linea(), linea(OV=204653, DIAS=3)])
        self.assertTrue(any("fecha de corte" in a for a in r.avisos))

    def test_cmmf_conflicto_y_faltante(self):
        filas = CMMF_OK[1] + [["1830009390", "X", "Y", "111", "X", "Y"]]
        r = correr([linea(**{"CMMF VIEJO": "999"})], cmmf=(COLUMNAS_CMMF, filas, [2, 3]))
        self.assertTrue(any("2 CMMF nuevos distintos" in e for e in r.errores))
        self.assertTrue(any("no están en la lista de productos" in a and "999" in a for a in r.avisos))


if __name__ == "__main__":
    unittest.main()
