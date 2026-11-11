# -*- coding: utf-8 -*-
"""
retirar_facturas.py

Retira del lote las facturas con errores de CODIGO que no se corrigen en la
IPRESS sino que hay que tramitar con TEDEF/SUSALUD:

  - coError 4028: codigo de producto (GTIN) de Tabla 4 que no esta en el
    catalogo DS 024-2005-SA  -> hay que pedir que lo agreguen.
  - coError 3029: Codigo de Clasificacion de Procedimiento/Servicio de
    Tabla 3 que no esta en el nomenclador de la IPRESS -> idem.

La factura se saca de TODAS las tablas (DFAC, DATE, DSER, DFAR, DDIA y las
demas), para que el resto del lote se pueda enviar ya. Cualquier otro error
del Excel que apunte a esa factura (p.ej. su Base Imponible) se marca como
"factura retirada" y ya no se procesa. La lista queda en la hoja "Facturas
retiradas" del reporte, con lote, factura, linea y codigo, lista para
enviarla a TEDEF; la factura se reenvia aparte cuando el codigo este dado de
alta.
"""
import re
import unicodedata

from . import specs as S
from .fixedwidth import get_field, extract_numdoc

COERRORES_RETIRO = {
    '4028': 'Codigo de medicamento/producto (GTIN) no registrado en el catalogo',
    '3029': 'Codigo de procedimiento/servicio no registrado en el nomenclador',
}


def _norm(s):
    s = ''.join(c for c in unicodedata.normalize('NFD', str(s or '')) if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s).strip().lower()


def motivo_retiro(row):
    """Devuelve el motivo si la fila del Excel es un error de codigo que
    obliga a retirar la factura, o None."""
    coerror = str(row.get('coerror') or '').strip()
    if coerror.endswith('.0'):
        coerror = coerror[:-2]
    if coerror in COERRORES_RETIRO:
        return COERRORES_RETIRO[coerror]
    tabla, campo = _norm(row.get('tabla')), _norm(row.get('campo'))
    if 'farmacia' in tabla and 'codigo de producto' in campo:
        return COERRORES_RETIRO['4028']
    if 'servicio' in tabla and 'codigo de clasificacion' in campo:
        return COERRORES_RETIRO['3029']
    return None


def _numdoc_de_linea(codigo_tabla, linea):
    spec = S.TABLE_SPECS[codigo_tabla]['fields']
    if 'NumDocPago' not in spec:
        return None
    return get_field(linea, spec, 'NumDocPago').strip()


def retirar_facturas_con_error_de_codigo(lote, error_rows, lote_numero=''):
    """Saca del lote las facturas con error 4028/3029. Modifica `lote` en
    sitio y marca las filas del Excel. Devuelve la lista de facturas
    retiradas (dicts para el reporte)."""
    detalle = {}   # numdoc -> lista de (motivo, linea, codigo)
    for row in error_rows:
        motivo = motivo_retiro(row)
        if not motivo:
            continue
        numdoc = extract_numdoc(row.get('campo_clave', ''))
        if not numdoc:
            continue
        detalle.setdefault(numdoc, []).append((motivo, row.get('nro_linea') or row.get('linea') or '',
                                               str(row.get('valor_observado') or '').strip()))
    if not detalle:
        return []

    lineas_quitadas = {nd: {} for nd in detalle}
    for codigo_tabla, entry in lote.tablas.items():
        conservar = []
        for linea in entry['lines']:
            nd = _numdoc_de_linea(codigo_tabla, linea)
            if nd in detalle:
                lineas_quitadas[nd][codigo_tabla] = lineas_quitadas[nd].get(codigo_tabla, 0) + 1
            else:
                conservar.append(linea)
        entry['lines'][:] = conservar   # en sitio: otros modulos guardan la referencia

    for row in error_rows:
        nd = extract_numdoc(row.get('campo_clave', ''))
        if nd in detalle and not lineas_quitadas[nd]:
            # la factura ya NO venia en el ZIP (p.ej. la sacaron antes de
            # pasar el lote por la herramienta): no se "retira" nada, solo
            # se deja constancia para la lista de TEDEF.
            motivos = '; '.join(sorted({m for m, _, _ in detalle[nd]}))
            row['_estado'] = 'Factura NO incluida en el ZIP'
            row['_accion'] = (f"La factura {nd} no viene en el ZIP de este lote (ya fue retirada antes). "
                              f"Motivo del error: {motivos}. Queda listada para tramitar con TEDEF.")
            row['_retirada'] = True
        elif nd in detalle:
            motivos = '; '.join(sorted({m for m, _, _ in detalle[nd]}))
            row['_estado'] = 'Factura RETIRADA del lote'
            row['_accion'] = (
                f"La factura {nd} se retiro del lote por: {motivos}. "
                + ('Este es el error que motivo el retiro; ' if motivo_retiro(row) else
                   'Este error ya no aplica porque la factura salio del lote; ')
                + "tramitar el codigo con TEDEF y reenviar la factura aparte."
            )
            row['_retirada'] = True

    retiradas = []
    for nd, items in detalle.items():
        quitadas = ', '.join(f"{t}: {n}" for t, n in sorted(lineas_quitadas[nd].items())) or 'NO venia en el ZIP (ya retirada antes)'
        for motivo, linea, codigo in items:
            retiradas.append({
                'lote': lote_numero, 'factura': nd, 'codigo_observado': codigo,
                'motivo': motivo, 'nro_linea_excel': linea, 'lineas_retiradas': quitadas,
            })
    return retiradas


def facturas_realmente_retiradas(retiradas):
    return sorted({r['factura'] for r in retiradas if not str(r.get('lineas_retiradas', '')).startswith('NO venia')})


def retirar_facturas_elegidas(lote, error_rows, avisos, seleccion, lote_numero=''):
    """Retira del lote las facturas que el usuario eligio (solo las que tienen
    un aviso de MEDICAMENTO o PROCEDIMIENTO; las de solo CIE10 no se retiran).
    Saca la factura de TODAS las tablas, marca sus filas del Excel como
    retiradas y devuelve (retiradas, avisos_restantes). Modifica `lote` y
    `error_rows` en sitio."""
    seleccion = {str(x).strip() for x in (seleccion or [])}
    retirables = {a['factura'] for a in avisos if a.get('clave') in ('medicamento', 'procedimiento')}
    elegidas = seleccion & retirables
    if not elegidas:
        return [], avisos

    lineas_quitadas = {nd: {} for nd in elegidas}
    for codigo_tabla, entry in lote.tablas.items():
        conservar = []
        for linea in entry['lines']:
            nd = _numdoc_de_linea(codigo_tabla, linea)
            if nd in elegidas:
                lineas_quitadas[nd][codigo_tabla] = lineas_quitadas[nd].get(codigo_tabla, 0) + 1
            else:
                conservar.append(linea)
        entry['lines'][:] = conservar

    retiradas, restantes = [], []
    for a in avisos:
        nd = a['factura']
        if nd not in elegidas:
            restantes.append(a)
            continue
        quitadas = ', '.join(f"{t}: {n}" for t, n in sorted(lineas_quitadas[nd].items())) \
            or 'NO venia en el ZIP (ya retirada antes)'
        retiradas.append({
            'lote': lote_numero, 'factura': nd, 'codigo_observado': a.get('codigo_observado', ''),
            'motivo': a.get('tipo', ''), 'nro_linea_excel': a.get('nro_linea_excel', ''),
            'lineas_retiradas': quitadas,
        })
    for row in error_rows:
        nd = extract_numdoc(row.get('campo_clave', ''))
        if nd in elegidas:
            row['_estado'] = 'Factura RETIRADA del lote'
            row['_accion'] = (f"La factura {nd} se retiro del lote (elegido por la clinica) por tener un codigo "
                              f"de medicamento o procedimiento observado. Tramitar el codigo con TEDEF y "
                              f"reenviar la factura aparte.")
            row['_retirada'] = True
    return retiradas, restantes
