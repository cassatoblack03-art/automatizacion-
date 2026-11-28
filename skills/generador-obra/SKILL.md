---
name: generador-obra
description: >-
  Integra estimaciones de obra pública en México (contratos a precios
  unitarios bajo la LOPSRM o la ley de obra estatal que aplique): números
  generadores por concepto, tabla de conceptos, resumen financiero con IVA,
  amortización de anticipo y retenciones, avance físico-financiero y cuadro
  de firmas, en Markdown o Excel. Úsala cuando el usuario mencione
  estimación, número generador, generador de obra, cuantificación, medición
  de obra, avance de obra, amortización de anticipo o conceptos de obra.
---

# Generador de Obra (estimaciones de obra pública)

## Reglas de oro

1. **Ningún cálculo de memoria.** Todo parcial, total, importe, IVA, amortización o
   retención sale de `scripts/calcula_estimacion.py` (o de fórmulas en el Excel). Nunca
   escribas una cifra que no haya producido el script.
2. **El estado vive en archivos, no en la conversación.** El contrato, el catálogo y el
   acumulado de cada estimación se guardan en un JSON por contrato
   (`<contrato>/estimacion_<N>.json`). Para la estimación N+1, lee el archivo de la N;
   si no existe, pídelo. No supongas acumulados.
3. **No inventes datos.** Si falta un PU, una medida o un porcentaje, pregúntalo. Si el
   usuario no lo sabe, márcalo como `[POR CONFIRMAR]` y no cierres la estimación.
4. **Las cantidades de contrato son fijas.** Vienen del catálogo firmado; el número
   generador mide lo ejecutado, no modifica lo contratado.
5. **Si el script devuelve errores, no entregues la estimación.** Muéstralos y pide la
   corrección. Los avisos se presentan al usuario antes del resultado.

## Paso 1. Datos del contrato (una vez por contrato)

Pídelos o léelos de un Excel o PDF del contrato:

| Dato | Nota |
|---|---|
| Obra, dependencia, número de contrato, contratista | |
| Origen de los recursos | Federal → LOPSRM. Estatal o municipal → la ley de obra local; confirma cuál. |
| Monto contratado sin IVA | Debe coincidir con la suma del catálogo (el script lo verifica). |
| Fecha de inicio y plazo en días naturales | |
| % de anticipo y si se pagó **con IVA** | Define cómo se calcula el IVA de cada estimación (ver Paso 4). |
| Retenciones pactadas | 5 al millar (federal, art. 191 LFD), 2 al millar ICIC si el contratista lo aceptó, fondo de garantía **solo si el contrato lo dice**. |
| Catálogo de conceptos | Clave, descripción, unidad, cantidad, PU y, si existe, la base de pago (criterio de medición). |
| Programa de ejecución | Para comparar el avance real contra el programado. |
| Formato de la dependencia | Si la dependencia tiene su formato oficial, ese manda sobre las plantillas de aquí. |

## Paso 2. Datos del período

- Número de estimación (consecutivo) y fechas de corte (periodicidad no mayor a un mes).
- ¿Es la estimación final? (se liquida todo el saldo de anticipo).
- Conceptos con avance y retenciones del período, por ejemplo la retención por atraso
  contra el programa (art. 46 Bis LOPSRM), como importe fijo.

## Paso 3. Número generador por concepto

Cada fila describe lo **medido en campo** en el período (ubicación, eje, tramo o
cadenamiento) e indica su croquis o foto de respaldo. Tipos de fila:

| Tipo | Fórmula | Uso |
|---|---|---|
| `prisma` (por defecto) | Largo × Ancho × Alto × Factor | Volúmenes, áreas y longitudes. Las medidas vacías valen 1. Si solo hay Factor, es un conteo de piezas. |
| `trapecio` | (Base mayor + base menor) / 2 × altura × largo × factor | Secciones trapeciales: cunetas, taludes, canales. |
| `areas_medias` | (Área 1 + Área 2) / 2 × distancia × factor | Terracerías entre dos estaciones (km 14+000 a 14+020). |
| `directo` | Cantidad × factor | Lotes, piezas o cantidades ya calculadas. |

- **Descuentos** (vanos, puertas, ventanas): fila con Factor negativo.
- **Abundamiento o compactación:** aplícalo solo si la base de pago del concepto mide en
  material suelto. Si paga "medido en banco" o "compacto", no lleva factor.
- Una fila sin medidas ni factor es un error, no un 1.
- Medir "% del presupuesto" no sustituye la medición. Si el usuario solo da un
  porcentaje, avísale que la supervisión pedirá medidas y croquis.

## Paso 4. Cálculo

Arma el JSON (ver `ejemplos/estimacion_ejemplo.json`) y ejecuta:

```bash
python3 scripts/calcula_estimacion.py <archivo>.json          # reporte Markdown
python3 scripts/calcula_estimacion.py <archivo>.json --json   # cifras para llenar el Excel
```

Lo que hace el script, para que puedas explicarlo:

- Cantidad del período = suma de parciales, redondeada a 2 decimales.
- Importe por concepto = REDONDEAR(cantidad × PU, 2); el total es la suma de renglones
  ya redondeados.
- **Amortización de anticipo** = % de anticipo × importe del período, sin pasar del saldo
  por amortizar. En la estimación final se amortiza todo el saldo (art. 143 RLOPSRM).
- **IVA:**
  - Anticipo pagado con IVA (lo normal): IVA = 16% × (importe − amortización). Así el
    IVA del anticipo no se cobra dos veces.
  - Anticipo pagado sin IVA: IVA = 16% × importe y la amortización se resta después.
  - Confirma con la dependencia cuál aplica: la diferencia es 16% de la amortización.
- **Retenciones:** se calculan sobre el importe del período sin IVA y se restan del total.
- **Validaciones:** numeración consecutiva, período mayor a un mes, fechas fuera del
  plazo, conceptos fuera de catálogo (extraordinarios, art. 59 LOPSRM), acumulados
  mayores que lo contratado (excedentes), cantidades negativas, filas vacías y catálogo
  que no suma el monto contratado.

## Paso 5. Salida, en este orden

1. Errores y avisos del script, si los hay.
2. Un número generador por concepto (plantilla A).
3. Tabla de conceptos: clave, descripción, unidad, cant. contrato, PU, cant. anterior,
   cant. período, importe período, cant. acumulada, importe acumulado, % avance.
4. Resumen financiero, tal como lo da el script.
5. Avance físico-financiero: monto y tiempo, y la comparación contra el programa si se
   tiene.
6. Lista de soportes que pide la residencia (art. 132 RLOPSRM): generadores, notas de
   bitácora, croquis, controles de calidad, pruebas de laboratorio, fotografías.
7. Cuadro de firmas: elaboró (superintendente del contratista), revisó (supervisión),
   autorizó (residente de obra de la dependencia). Ajusta los cargos al formato local.

### Plantilla A — Número generador

```
NÚMERO GENERADOR
Obra: {obra} | Contrato: {contrato} | Contratista: {contratista}
Estimación N° {n} | Período: {inicio} al {fin}
Concepto: {clave} — {descripción} ({unidad})

No. | Ubicación / eje / cadenamiento | Descripción | Largo | Ancho | Alto | Factor | Parcial | Croquis
...
                                                            TOTAL: {total} {unidad}
Elaboró: ________  Revisó: ________  Fecha: {fecha}
```

## Excel

- Si existe `assets/plantilla_estimacion.xlsx`, **llénala**; no generes el libro desde
  cero cada vez. Si no existe, crea el libro con openpyxl y fórmulas vivas (no valores
  pegados), y verifica que las cifras coincidan con la salida `--json` del script.
- Hojas: PORTADA, CATALOGO (cantidades fijas), GEN_[clave], ESTIMACION_[N], RESUMEN_FIN,
  AVANCE, HISTORIAL (una columna de cantidades por estimación; de ahí sale el "acumulado
  anterior", sin copiar a mano) y FIRMAS.
- Formatos: importes `$#,##0.00`; cantidades `#,##0.00`; porcentajes `0.00%`. Fechas
  `dd/mmm/aaaa` con meses en español (04/Ene/2027).

## Siguiente estimación

1. Lee `estimacion_<N>.json` y copia su número, sus cantidades acumuladas por concepto y
   el anticipo amortizado acumulado a `estimacion_anterior` y `acumulado_anterior`.
2. Vacía los generadores del período.
3. Guarda el resultado como `estimacion_<N+1>.json`.

## Normatividad de referencia (verifica el texto vigente)

- LOPSRM: arts. 46 Bis (penas y retenciones), 54 (estimaciones y plazos), 59 (convenios,
  excedentes y extraordinarios).
- RLOPSRM: art. 132 (documentos de la estimación), art. 143 (amortización de anticipo).
- Ley Federal de Derechos, art. 191 (5 al millar).
- Si los recursos no son federales, aplica la ley de obra estatal o municipal y sus
  formatos.
