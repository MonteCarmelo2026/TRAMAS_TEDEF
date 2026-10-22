# -*- coding: utf-8 -*-
"""
fix_monto_exonerado.py

Corrige el error tipico 1101 (Tabla 1 / DFAC, campo 17 "Monto Exonerado de
IGV"): ese campo debe ser EXACTAMENTE igual a la sumatoria del campo
"Gasto en productos, servicios o medicamentos exonerados de IGV" de
Tabla 2 (DATE.GastoExoneradoIGV) de la prestacion.

ESTE ERROR CASI SIEMPRE APARECE JUNTO AL 1107 (Base Imponible), porque
ambas reglas leen el mismo campo GastoExoneradoIGV de Tabla 2:

    1101: DFAC.MontoExoneradoIGV == T2.GastoExoneradoIGV
    1107: DFAC.BaseImponible     == T2.TotalGastosCubiertos - DFAC.MontoExoneradoIGV
                                     - (T2.CopagoFijoAfecto + T2.CopagoVariableAfecto)

Por eso, cada vez que otro modulo (fix_gastos_tabla2.py o
fix_tolerancia_monto.py) recalcula GastoExoneradoIGV de Tabla 2 porque
encontro una suma real distinta en Tabla 3/4, hay que volver a validar
ESTE campo tambien -- no solo Base Imponible -- o se puede "arreglar" el
1107 dejando roto el 1101 sin que el reporte lo avise (fue exactamente lo
que paso la primera vez que este caso se resolvio a mano: se corrigio
Base Imponible, y en la siguiente validacion aparecio un 1101 nuevo).

REGLA DE ORO (igual que en el resto del sistema): la Tabla 1 (DFAC) NUNCA
se modifica. Si el descuadre es chico (redondeo, <= UMBRAL_AJUSTE_SEGURO)
se ajusta un item EXONERADO ('D') de Tabla 4 (o, en su defecto, de Tabla
3). Si es grande, se deja para revision manual explicando el numero
exacto de la diferencia -- nunca se fuerza un ajuste grande de forma
automatica.
"""
from . import specs as S
from .fixedwidth import get_field, set_field, num, money, extract_numdoc
from .matcher import find_single_record, lines_for_numdoc
from .gastos_calc import recalcular_gastos_prestacion, advertir_si_rompe_tolerancia

UMBRAL_AJUSTE_SEGURO = 1.00


def _log(reporte, **kw):
    reporte.append(kw)


def fix_monto_exonerado_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines, reporte,
                                    excluir_dfar=None, excluir_dser=None, pendientes=None):
    """Revalida (y, si el descuadre es chico, corrige) el campo 17 de DFAC
    (MontoExoneradoIGV) contra T2.GastoExoneradoIGV para una factura
    puntual. Devuelve (aplicado: bool, mensaje: str, delta: float).

    El delta se devuelve ademas del mensaje porque fix_tolerancia_monto.py
    lo necesita para poder detectar y reportar con claridad los casos en
    los que un ajuste de tolerancia deja un descuadre irreconciliable
    contra DFAC (ver _detectar_conflicto en fix_tolerancia_monto.py).
    """
    excluir_dfar = excluir_dfar or set()
    excluir_dser = excluir_dser or set()
    spec1, spec2, spec3, spec4 = S.DFAC, S.DATE, S.DSER, S.DFAR

    i1 = find_single_record(dfac_lines, spec1, numdoc)
    if i1 is None:
        msg = 'No se encontro la factura en DFAC; no se pudo validar el Monto Exonerado de IGV.'
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        return False, msg, 0.0

    exonerado_dfac = num(get_field(dfac_lines[i1], spec1, 'MontoExoneradoIGV'))

    i2 = find_single_record(date_lines, spec2, numdoc)
    if i2 is None:
        msg = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo validar el Monto Exonerado de IGV.'
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        return False, msg, 0.0

    exonerado_t2 = num(get_field(date_lines[i2], spec2, 'GastoExoneradoIGV'))
    delta = round(exonerado_dfac - exonerado_t2, 2)

    if abs(delta) < 0.005:
        msg = ('El Monto Exonerado de IGV de DFAC ya coincidia con Tabla 2 (GastoExoneradoIGV); '
               'no se requirio ningun ajuste.')
        _log(reporte, numdoc=numdoc, ok=True, motivo=msg)
        return False, msg, delta

    if abs(delta) > UMBRAL_AJUSTE_SEGURO:
        msg = (
            f"El Monto Exonerado de IGV de DFAC ({exonerado_dfac:.2f}) no coincide con la suma real de "
            f"Tabla 2 (GastoExoneradoIGV: {exonerado_t2:.2f}); la diferencia ({delta:+.2f}) es DEMASIADO "
            f"GRANDE para ser un redondeo y NO se aplico ningun ajuste automatico. Revisar manualmente "
            f"antes de reenviar."
        )
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        if pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(Monto Exonerado de IGV)',
                'candidatos': (
                    f"Descuadre de {delta:+.2f} soles entre DFAC.MontoExoneradoIGV ({exonerado_dfac:.2f}) "
                    f"y Tabla 2 GastoExoneradoIGV ({exonerado_t2:.2f}). Revisar manualmente."
                ),
            })
        return False, msg, delta

    # ajuste chico (redondeo): se busca un item marcado EXONERADO ('D') en
    # Farmacia (preferido) o, si no hay, en Servicios, para absorberlo.
    idx_farmacia = [
        i for i in lines_for_numdoc(dfar_lines, spec4, numdoc)
        if i not in excluir_dfar and get_field(dfar_lines[i], spec4, 'ProductoExento').strip() == 'D'
    ]
    if idx_farmacia:
        i_target = idx_farmacia[0]
        monto_actual = num(get_field(dfar_lines[i_target], spec4, 'MontoPresentado'))
        monto_nuevo = round(monto_actual + delta, 2)
        dfar_lines[i_target] = set_field(dfar_lines[i_target], spec4, 'MontoPresentado', money(monto_nuevo))
        recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                     solo_campos={'GastoExoneradoIGV'})
        codigo_prod = get_field(dfar_lines[i_target], spec4, 'CodigoProducto').strip()
        advertir_si_rompe_tolerancia(numdoc, dfar_lines, spec4, i_target, 'CantidadVenta', pendientes,
                                      f"Producto de farmacia {codigo_prod} (Tabla 4, ajustado por Monto Exonerado de IGV)")
        msg = (
            f"Monto Exonerado de IGV de DFAC ({exonerado_dfac:.2f}) NO se modifico. Se ajusto {delta:+.2f} "
            f"en el producto de farmacia exonerado {codigo_prod} (Tabla 4: {monto_actual:.2f} -> "
            f"{monto_nuevo:.2f}) y se recalculo GastoExoneradoIGV de Tabla 2, para que cuadre exactamente "
            f"con el valor ya declarado en DFAC."
        )
        _log(reporte, numdoc=numdoc, ok=True, tabla_ajustada='DFAR (Tabla 4 - item exonerado)',
             producto=codigo_prod, monto_antes=f"{monto_actual:.2f}", monto_despues=f"{monto_nuevo:.2f}",
             delta=f"{delta:+.2f}", motivo=msg)
        return True, msg, delta

    idx_servicio = [
        i for i in lines_for_numdoc(dser_lines, spec3, numdoc)
        if i not in excluir_dser and get_field(dser_lines[i], spec3, 'ServicioExento').strip() == 'D'
    ]
    if idx_servicio:
        i_target = idx_servicio[0]
        monto_actual = num(get_field(dser_lines[i_target], spec3, 'MontoPresentado'))
        monto_nuevo = round(monto_actual + delta, 2)
        dser_lines[i_target] = set_field(dser_lines[i_target], spec3, 'MontoPresentado', money(monto_nuevo))
        recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                     solo_campos={'GastoExoneradoIGV'})
        desc = get_field(dser_lines[i_target], spec3, 'DescripcionServicio').strip()
        advertir_si_rompe_tolerancia(numdoc, dser_lines, spec3, i_target, 'NumVeces', pendientes,
                                      f"Servicio '{desc}' (Tabla 3, ajustado por Monto Exonerado de IGV)")
        msg = (
            f"Monto Exonerado de IGV de DFAC ({exonerado_dfac:.2f}) NO se modifico. No habia productos de "
            f"farmacia exonerados disponibles, asi que se ajusto {delta:+.2f} en el servicio exonerado "
            f"'{desc}' (Tabla 3: {monto_actual:.2f} -> {monto_nuevo:.2f}) y se recalculo GastoExoneradoIGV "
            f"de Tabla 2."
        )
        _log(reporte, numdoc=numdoc, ok=True, tabla_ajustada='DSER (Tabla 3 - item exonerado)',
             monto_antes=f"{monto_actual:.2f}", monto_despues=f"{monto_nuevo:.2f}",
             delta=f"{delta:+.2f}", motivo=msg)
        return True, msg, delta

    msg = (
        f"Se necesitaria un ajuste de {delta:+.2f} para que el Monto Exonerado de IGV de DFAC "
        f"({exonerado_dfac:.2f}) cuadre con Tabla 2 (GastoExoneradoIGV: {exonerado_t2:.2f}), pero no hay "
        f"ningun producto de farmacia ni servicio marcado como exonerado ('D') disponible para absorberlo. "
        f"Revisar manualmente."
    )
    _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
    if pendientes is not None:
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': '(Monto Exonerado de IGV)',
            'candidatos': f"Descuadre de {delta:+.2f} soles sin item exonerado disponible para ajustar.",
        })
    return False, msg, delta


def fix_monto_exonerado(lote, error_rows, reporte, pendientes=None):
    """Recorre las filas del Excel de errores que correspondan a coError
    1101 ('Monto Exonerado de IGV', Tabla 1/Factura) y corrige cada una."""
    dfac_lines = lote.get_lines('DFAC')
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')

    if not dfac_lines or not date_lines:
        return

    resultados_por_numdoc = {}
    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = (row.get('campo') or '').lower()
        if 'factura' not in tabla_txt:
            continue
        if 'exonerad' not in campo_txt:
            continue

        numdoc = extract_numdoc(row.get('campo_clave', ''))
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        row['_estado'] = 'Reconocido: Monto Exonerado de IGV (Tabla 1)'
        if numdoc in resultados_por_numdoc:
            if not row.get('_aplicado'):
                row['_accion'] = resultados_por_numdoc[numdoc]
            continue

        aplicado, msg, _delta = fix_monto_exonerado_for_numdoc(
            numdoc, dfac_lines, date_lines, dser_lines, dfar_lines, reporte, pendientes=pendientes)
        resultados_por_numdoc[numdoc] = msg
        if aplicado:
            row['_aplicado'] = True
            row['_accion'] = msg
        elif not row.get('_aplicado'):
            row['_accion'] = msg
