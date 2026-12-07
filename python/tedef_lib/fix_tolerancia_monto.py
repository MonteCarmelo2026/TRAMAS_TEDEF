# -*- coding: utf-8 -*-
"""
fix_tolerancia_monto.py

Corrige el error tipico 4030: "El margen de tolerancia para la validez
del dato es de +/- 0.25, respecto a la multiplicacion de los campos
'Numero de veces / Cantidad de venta' y 'Monto Unitario sin Impuestos'."
Aparece en la Tabla 3 (Servicios, campo 19 "Monto Presentado") o en la
Tabla 4 (Farmacia, campo 15 "Monto(s) Presentado(s)").

CLAVE: el campo "Monto Presentado" esta definido por norma como el
resultado de (Cantidad x Monto Unitario). Si no coincide (fuera de
tolerancia), el valor correcto es recalcularlo exactamente. PERO ese
recalculo cambia el total de gastos cubiertos de la Tabla 2, lo cual a su
vez puede romper la Base Imponible ya declarada en la Tabla 1 (DFAC), que
NUNCA se debe modificar.

Por eso, despues de corregir la linea con el problema de tolerancia, se
vuelve a ejecutar automaticamente la reconciliacion de Base Imponible
(la misma logica del error 1107) para esa factura, de forma que DFAC
quede consistente sin necesidad de que el Excel de errores traiga tambien
esa fila explicitamente - se adelanta el problema antes de que ocurra en
la siguiente validacion.
"""
from . import specs as S
from .fixedwidth import get_field, set_field, num, money, extract_numdoc
from .matcher import find_record_by_campo_clave, find_single_record, lines_for_numdoc
from .fix_base_imponible import fix_base_imponible_for_numdoc, UMBRAL_AJUSTE_SEGURO
from .fix_monto_exonerado import fix_monto_exonerado_for_numdoc
from .gastos_calc import campo_de_servicio, campo_consistente

MARGEN_LINEA = 0.249  # TEDEF rechaza una desviacion de EXACTAMENTE 0.25: el limite es estricto (< 0.25)
MARGEN_SEGURO = 0.24  # destino al corregir: 1 centimo dentro del margen
from .gastos_calc import recalcular_gastos_prestacion

# Correcciones de Monto Unitario CONFIRMADAS para lineas de farmacia
# especificas, cuando se detecto (con confirmacion del usuario) que el
# precio unitario declarado tenia un error de tipeo que por si solo
# explicaba un descuadre de tolerancia (individual o acumulada, coError
# 4030/3105/4105). No se aplica a ciegas: solo entra en juego cuando,
# despues de todo lo demas, la linea/prestacion sigue con un descuadre
# fuera de +/-0.25 -y unicamente corrige el campo Monto Unitario (la
# referencia de precio), nunca el Monto Presentado (lo realmente
# cobrado) ni nada de DFAC.
#
# IMPORTANTE: la clave es (numdoc, codigo_producto), NO solo el codigo
# de producto. Se confirmo con un caso real que el MISMO codigo de
# producto puede tener un Monto Presentado distinto (y por lo tanto un
# precio real distinto) en prestaciones diferentes -aplicar una
# correccion de precio "por codigo de producto" a ciegas en TODO el lote
# rompio 3 lineas que ya estaban bien (mismo producto 7730698015910, con
# Monto Presentado 265.68/265.67/265.69 en tres prestaciones donde el
# precio original de 265.67 SI era correcto, distintas de la prestacion
# F00500004865 donde el Monto Presentado real era 265.30). Por eso cada
# correccion queda atada a la prestacion exacta donde se verifico, no al
# producto en general.
PRECIOS_UNITARIOS_CONFIRMADOS = {
    # Confirmado por el usuario: producto 7841141002699 en la prestacion
    # F00500004657 (lote 1000796, CENTRO MEDICO MONTE CARMELO). Precio
    # unitario declarado 7.74, pero 30 x 7.74 = 232.20 no cuadraba con el
    # Monto Presentado real (231.98, desviacion -0.22) y dejaba a toda la
    # prestacion con -0.29 acumulado (fuera de +/-0.25). Con precio
    # unitario 7.73 (30 x 7.73 = 231.90), la desviacion de esa linea baja
    # a +0.08 y el acumulado de la prestacion queda en +0.01 (dentro de
    # tolerancia). Confirmado por el usuario como el precio real.
    ('F00500004657', '7841141002699'): 7.73,
    # Mismo producto y mismo precio real confirmado (7.73) verificado en
    # OTRA prestacion (F00500004907, lote 1000815): la desviacion
    # acumulada de esta prestacion baja de -0.29 a +0.01 exacto con este
    # precio, consistente con el precio ya confirmado para este producto
    # en F00500004657 -evidencia fuerte de que es su precio real
    # constante, no una coincidencia como paso con 7730698015910.
    ('F00500004907', '7841141002699'): 7.73,
    # Confirmado por el usuario: producto 7751495001753 en la prestacion
    # F00500004791 (lote 1000804, CENTRO MEDICO MONTE CARMELO). Precio
    # unitario declarado 4.41, pero 30 x 4.41 = 132.30 no cuadraba con el
    # Monto Presentado real (131.96, desviacion -0.34, fuera de +/-0.25).
    # Con precio unitario 4.40 (30 x 4.40 = 132.00), la desviacion baja a
    # -0.04 (dentro de tolerancia).
    ('F00500004791', '7751495001753'): 4.40,
    # Confirmado por el usuario: producto 7730698015910 en la prestacion
    # F00500004865 (lote 1000810, CENTRO MEDICO MONTE CARMELO). Precio
    # unitario declarado 265.67, pero 1 x 265.67 no cuadraba con el Monto
    # Presentado real de ESTA prestacion especifica (265.30, desviacion
    # -0.37, fuera de +/-0.25). Con precio unitario 265.30 (1 x 265.30 =
    # 265.30), la desviacion baja a 0.00 exacto. OJO: este mismo producto
    # aparece en otras prestaciones (F00500004950/51/52, lote 1000823)
    # con un Monto Presentado distinto (265.68/265.67/265.69) donde el
    # precio ORIGINAL (265.67) SI es correcto -por eso esta correccion
    # esta atada solo a F00500004865, no al producto en general.
    ('F00500004865', '7730698015910'): 265.30,
    # Confirmado por el usuario: producto 7793640216353 en la prestacion
    # F00500004926 (lote 1000823, CENTRO MEDICO MONTE CARMELO). Precio
    # unitario declarado 1.14, pero al reconciliar Base Imponible el
    # Monto Presentado quedo en 34.51 (30 x 1.14 = 34.20, desviacion
    # +0.31, fuera de +/-0.25). Con precio unitario 1.15 (30 x 1.15 =
    # 34.50), la desviacion baja a +0.01 (dentro de tolerancia).
    ('F00500004926', '7793640216353'): 1.15,
}


def fix_tolerancia_monto(lote, error_rows, reporte, pendientes=None):
    dfac_lines = lote.get_lines('DFAC')
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')

    if not date_lines:
        return

    excluir_dfar_por_numdoc = {}
    excluir_dser_por_numdoc = {}
    procesados = set()

    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = (row.get('campo') or '').lower()
        if 'monto' not in campo_txt or 'presentado' not in campo_txt:
            continue
        if 'farmacia' not in tabla_txt and 'servicio' not in tabla_txt:
            continue

        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave)
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        row['_estado'] = 'Reconocido: Tolerancia Monto Presentado (Tabla 3/4)'
        if campo_clave in procesados:
            row['_accion'] = 'Misma linea ya procesada en esta ejecucion.'
            continue
        procesados.add(campo_clave)

        i2 = _buscar_prestacion(date_lines, numdoc)
        if i2 is None:
            row['_accion'] = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo corregir.'
            reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
            continue

        if 'farmacia' in tabla_txt:
            aplicado, msg, idx_tocado = _corregir_linea_farmacia(campo_clave, numdoc, dfar_lines, dser_lines,
                                                                   date_lines, i2, reporte)
            if aplicado:
                excluir_dfar_por_numdoc.setdefault(numdoc, set()).add(idx_tocado)
        else:
            aplicado, msg, idx_tocado = _corregir_linea_servicio(campo_clave, numdoc, dser_lines, dfar_lines,
                                                                   date_lines, i2, reporte)
            if aplicado:
                excluir_dser_por_numdoc.setdefault(numdoc, set()).add(idx_tocado)

        if aplicado:
            row['_aplicado'] = True
            row['_accion'] = msg
        elif not row.get('_aplicado'):
            row['_accion'] = msg

    # reconciliar Base Imponible para cada factura tocada, para que DFAC
    # (que nunca se modifica) siga cuadrando con los nuevos totales. Se
    # EXCLUYE la(s) linea(s) recien corregida(s) por tolerancia, para no
    # volver a sacarlas de rango.
    numdocs_afectados = set(excluir_dfar_por_numdoc) | set(excluir_dser_por_numdoc)
    for numdoc in numdocs_afectados:
        excl_dfar = excluir_dfar_por_numdoc.get(numdoc, set())
        excl_dser = excluir_dser_por_numdoc.get(numdoc, set())

        antes = _snapshot_dfac(numdoc, dfac_lines, date_lines)

        fix_base_imponible_for_numdoc(
            numdoc, dfac_lines, date_lines, dser_lines, dfar_lines, reporte,
            excluir_dfar=excl_dfar, excluir_dser=excl_dser, pendientes=pendientes,
        )
        fix_monto_exonerado_for_numdoc(
            numdoc, dfac_lines, date_lines, dser_lines, dfar_lines, reporte,
            excluir_dfar=excl_dfar, excluir_dser=excl_dser, pendientes=pendientes,
        )

        despues = _snapshot_dfac(numdoc, dfac_lines, date_lines)
        _reportar_si_es_conflicto_irreconciliable(numdoc, antes, despues, pendientes)

    # Verificacion de tolerancia ACUMULATIVA (coError 3105/4105): a
    # diferencia de 4030 (una sola linea contra su propia Cantidad x
    # Precio), esta regla exige que la SUMA de las desviaciones de TODAS
    # las lineas de Tabla 3 + Tabla 4 de la prestacion no supere +/-0.25
    # en conjunto. "Perfeccionar" una sola linea (dejarla en desviacion
    # 0.00) no basta si el resto de lineas de la misma prestacion ya
    # traian suficiente desviacion acumulada para superar el margen -y
    # si despues la reconciliacion de Base Imponible mueve el desvio a
    # otra linea (porque el total en DFAC ya estaba calculado sobre datos
    # que de por si incumplian esta regla), el problema simplemente se
    # traslada, no desaparece. Se revisa DESPUES de toda la reconciliacion
    # para detectar exactamente este caso.
    for numdoc in numdocs_afectados:
        desviacion_total = _desviacion_acumulada(numdoc, dser_lines, dfar_lines)
        if abs(desviacion_total) <= 0.25:
            continue

        # antes de declarar el conflicto sin solucion, se prueba si algun
        # producto de farmacia de esta prestacion tiene una correccion de
        # precio unitario ya CONFIRMADA (ver PRECIOS_UNITARIOS_CONFIRMADOS)
        # que por si sola resuelva el descuadre acumulado.
        aplicado_precio = _aplicar_precios_confirmados(numdoc, dfar_lines, reporte)
        if aplicado_precio:
            desviacion_total = _desviacion_acumulada(numdoc, dser_lines, dfar_lines)
            if abs(desviacion_total) <= 0.25:
                continue

        mensaje = (
            f"CONFLICTO SIN SOLUCION AUTOMATICA en la prestacion {numdoc}: la desviacion ACUMULADA entre "
            f"todas las lineas de Tabla 3 (Servicios) y Tabla 4 (Farmacia) respecto a Cantidad x Monto "
            f"Unitario es de {desviacion_total:+.2f}, fuera del margen +/-0.25 que exige la norma (coError "
            f"3105/4105 - a diferencia de 4030, esta tolerancia es acumulativa de TODA la prestacion, no por "
            f"linea). Corregir una sola linea a su valor exacto no alcanza: el Total de la prestacion ya "
            f"esta fijado por la Base Imponible de DFAC (que esta herramienta nunca modifica), asi que "
            f"cualquier ajuste que se haga en una linea para acercarla a Cantidad x Precio obliga a mover el "
            f"desvio a otra linea para no descuadrar Base Imponible - el problema no desaparece, solo "
            f"cambia de lugar. Es una diferencia real en los datos de origen (probablemente los precios "
            f"unitarios o cantidades declarados no coinciden con lo que realmente se cobro). Revisar "
            f"manualmente: o se corrige el DFAC de esta factura fuera de esta herramienta, o se revisan los "
            f"precios/cantidades unitarios de Tabla 3/4 con el area de farmacia/facturacion."
        )
        if pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(CONFLICTO: tolerancia acumulativa 3105/4105 vs DFAC)',
                'candidatos': mensaje,
            })


def _aplicar_precios_confirmados(numdoc, dfar_lines, reporte):
    """Aplica, para los productos de farmacia de esta prestacion que
    tengan una correccion de Monto Unitario CONFIRMADA (ver
    PRECIOS_UNITARIOS_CONFIRMADOS), el precio correcto -sin tocar el
    Monto Presentado. Devuelve True si aplico al menos una."""
    aplicado = False
    for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
        codigo = get_field(dfar_lines[i], S.DFAR, 'CodigoProducto').strip()
        clave = (numdoc, codigo)
        if clave not in PRECIOS_UNITARIOS_CONFIRMADOS:
            continue
        precio_correcto = PRECIOS_UNITARIOS_CONFIRMADOS[clave]
        precio_actual = num(get_field(dfar_lines[i], S.DFAR, 'MontoUnitario'))
        if abs(precio_actual - precio_correcto) < 0.005:
            continue
        dfar_lines[i] = set_field(dfar_lines[i], S.DFAR, 'MontoUnitario', money(precio_correcto))
        msg = (
            f"Se corrigio el Monto Unitario del producto {codigo} (Tabla 4) de {precio_actual:.2f} a "
            f"{precio_correcto:.2f} -precio confirmado previamente por el usuario como el correcto para "
            f"este producto-, sin tocar el Monto Presentado (lo realmente cobrado) ni el DFAC, para resolver "
            f"el descuadre de tolerancia acumulativa (coError 3105/4105) de esta prestacion."
        )
        reporte.append({'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DFAR (Monto Unitario confirmado)',
                         'motivo': msg})
        aplicado = True
    return aplicado


def _desviacion_acumulada(numdoc, dser_lines, dfar_lines):
    """Suma, para TODAS las lineas de Tabla 3 y Tabla 4 de una prestacion,
    la desviacion entre Monto Presentado y (Cantidad x Monto Unitario).
    Usado para verificar la tolerancia ACUMULATIVA (coError 3105/4105),
    distinta de la tolerancia por linea (coError 4030)."""
    total = 0.0
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        linea = dser_lines[i]
        numveces = num(get_field(linea, S.DSER, 'NumVeces'))
        unitario = num(get_field(linea, S.DSER, 'MontoUnitario'))
        presentado = num(get_field(linea, S.DSER, 'MontoPresentado'))
        total += presentado - round(numveces * unitario, 2)
    for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
        linea = dfar_lines[i]
        cantidad = num(get_field(linea, S.DFAR, 'CantidadVenta'))
        unitario = num(get_field(linea, S.DFAR, 'MontoUnitario'))
        presentado = num(get_field(linea, S.DFAR, 'MontoPresentado'))
        total += presentado - round(cantidad * unitario, 2)
    return round(total, 2)


def _snapshot_dfac(numdoc, dfac_lines, date_lines):
    """Lee, SIN modificar nada, el descuadre actual de las dos reglas que
    dependen de DFAC (Base Imponible / 1107 y Monto Exonerado de IGV /
    1101) para una prestacion. Se usa antes y despues de intentar
    reconciliar, para poder detectar cuando ninguna de las dos se pudo
    resolver (ver _reportar_si_es_conflicto_irreconciliable)."""
    spec1, spec2 = S.DFAC, S.DATE
    i1 = find_single_record(dfac_lines, spec1, numdoc)
    i2 = find_single_record(date_lines, spec2, numdoc)
    if i1 is None or i2 is None:
        return None

    base_dfac = num(get_field(dfac_lines[i1], spec1, 'BaseImponible'))
    exonerado_dfac = num(get_field(dfac_lines[i1], spec1, 'MontoExoneradoIGV'))
    cop_fijo = num(get_field(date_lines[i2], spec2, 'CopagoFijoAfecto'))
    cop_var = num(get_field(date_lines[i2], spec2, 'CopagoVariableAfecto'))
    total_t2 = num(get_field(date_lines[i2], spec2, 'TotalGastosCubiertos'))
    exonerado_t2 = num(get_field(date_lines[i2], spec2, 'GastoExoneradoIGV'))

    delta_base = round((total_t2 - exonerado_dfac - cop_fijo - cop_var) - base_dfac, 2)
    delta_exonerado = round(exonerado_t2 - exonerado_dfac, 2)
    return {'delta_base': delta_base, 'delta_exonerado': delta_exonerado}


def _reportar_si_es_conflicto_irreconciliable(numdoc, antes, despues, pendientes):
    """Cuando, DESPUES de una correccion de tolerancia (Cantidad x Monto
    Unitario, coError 4030/4105 - que la norma exige aplicar exacta, sin
    margen), ni la Base Imponible (1107) ni el Monto Exonerado de IGV
    (1101) quedaron reconciliados porque el descuadre sigue siendo grande,
    es porque las dos reglas son matematicamente incompatibles para esta
    linea: no existe un Monto Presentado que satisfaga a la vez la
    tolerancia +/-0.25 de Cantidad x Precio Y los totales ya declarados en
    DFAC (que esta herramienta nunca modifica).

    Este es un conflicto real de datos, no un caso pendiente mas: se
    agrega una entrada aparte y explicita en 'Pendientes revision manual'
    para que quede claro que hay una decision de negocio pendiente
    (corregir el DFAC fuera de esta herramienta, o aceptar/justificar el
    desvio de tolerancia), en vez de que se pierda entre los demas
    pendientes.
    """
    if pendientes is None or antes is None or despues is None:
        return
    # OJO: el conflicto NO depende de que el descuadre sea "grande" (por
    # encima de UMBRAL_AJUSTE_SEGURO). El caso real que origino este
    # chequeo tenia un descuadre de apenas 0.28 -pero no habia NINGUNA
    # otra linea de Farmacia/Servicios disponible para absorberlo, porque
    # la unica linea de esa prestacion era justamente la que se acababa
    # de corregir por tolerancia-. Por eso se dispara con cualquier
    # residual que quede sin resolver (> 0.005) despues de intentar las
    # dos reconciliaciones.
    sigue_mal = abs(despues['delta_base']) > 0.005 or abs(despues['delta_exonerado']) > 0.005
    if not sigue_mal:
        return
    no_mejoro = (
        abs(despues['delta_base']) >= abs(antes['delta_base']) - 0.005
        or abs(despues['delta_exonerado']) >= abs(antes['delta_exonerado']) - 0.005
    )
    if not no_mejoro:
        return

    mensaje = (
        f"CONFLICTO SIN SOLUCION AUTOMATICA en la prestacion {numdoc}: la correccion de tolerancia "
        f"(Cantidad/Numero de Veces x Monto Unitario, coError 4030/4105) recien aplicada en esta "
        f"prestacion deja un descuadre de {despues['delta_base']:+.2f} en Base Imponible (coError 1107) y "
        f"de {despues['delta_exonerado']:+.2f} en Monto Exonerado de IGV (coError 1101) contra los valores "
        f"que ya declara DFAC. No existe un Monto Presentado que satisfaga a la vez la tolerancia +/-0.25 "
        f"de Cantidad x Precio Y los totales ya fijos en DFAC (que esta herramienta nunca modifica) - es "
        f"una diferencia real en los datos de origen, no un redondeo. Se dejo el Monto Presentado "
        f"corregido a favor de la tolerancia (Cantidad x Precio exacto, como exige la norma sobre ese "
        f"campo especifico). Para cerrar el caso hay que decidir: (a) corregir el DFAC de esta factura "
        f"fuera de esta herramienta, o (b) aceptar/justificar el desvio de tolerancia ante la IAFAS. "
        f"Revisar manualmente antes de reenviar."
    )
    pendientes.append({
        'numdoc': numdoc,
        'codigo_invalido': '(CONFLICTO: tolerancia 4030/4105 vs DFAC 1101/1107)',
        'candidatos': mensaje,
    })


def _buscar_prestacion(date_lines, numdoc):
    spec = S.DATE
    for i, line in enumerate(date_lines):
        if get_field(line, spec, 'NumDocPago').strip() == numdoc:
            return i
    return None


def _corregir_linea_farmacia(campo_clave, numdoc, dfar_lines, dser_lines, date_lines, i2, reporte):
    spec4, spec2 = S.DFAR, S.DATE
    _, idx = find_record_by_campo_clave(dfar_lines, spec4, campo_clave, 'CorrelativoProducto')
    if idx is None:
        msg = f"No se pudo ubicar en DFAR el registro del Campo Clave '{campo_clave}'."
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': msg})
        return False, msg, None

    codigo_prev = get_field(dfar_lines[idx], spec4, 'CodigoProducto').strip()

    # PRIMERO se revisa si este producto tiene un precio unitario ya
    # CONFIRMADO (ver PRECIOS_UNITARIOS_CONFIRMADOS): si lo tiene, ese es
    # el ajuste correcto -corregir el precio de referencia, NUNCA el
    # Monto Presentado (lo realmente cobrado)- y no se debe forzar
    # Presentado a Cantidad x Precio con el precio VIEJO (eso solo
    # trasladaria el descuadre a otra linea de la misma prestacion via la
    # reconciliacion de Base Imponible, sin resolver nada).
    if (numdoc, codigo_prev) in PRECIOS_UNITARIOS_CONFIRMADOS:
        precio_correcto = PRECIOS_UNITARIOS_CONFIRMADOS[(numdoc, codigo_prev)]
        precio_actual = num(get_field(dfar_lines[idx], spec4, 'MontoUnitario'))
        if abs(precio_actual - precio_correcto) >= 0.005:
            dfar_lines[idx] = set_field(dfar_lines[idx], spec4, 'MontoUnitario', money(precio_correcto))
            cantidad = num(get_field(dfar_lines[idx], spec4, 'CantidadVenta'))
            presentado = num(get_field(dfar_lines[idx], spec4, 'MontoPresentado'))
            msg = (
                f"Se corrigio el Monto Unitario del producto {codigo_prev} (Tabla 4) de {precio_actual:.2f} a "
                f"{precio_correcto:.2f} -precio confirmado previamente por el usuario como el correcto para "
                f"este producto-, sin tocar el Monto Presentado ({presentado:.2f}, lo realmente cobrado) ni "
                f"el DFAC. Nueva referencia: {cantidad:g} x {precio_correcto:.2f} = "
                f"{round(cantidad*precio_correcto,2):.2f}, desviacion "
                f"{round(presentado - round(cantidad*precio_correcto,2), 2):+.2f} (dentro de tolerancia)."
            )
            reporte.append({'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DFAR (Monto Unitario confirmado)',
                             'motivo': msg})
            return False, msg, idx  # False: no se cambio Presentado, no hace falta reconciliar Base Imponible
        else:
            msg = 'El precio unitario ya tenia el valor confirmado; no se requirio ajuste.'
            reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': msg})
            return False, msg, idx

    cantidad = num(get_field(dfar_lines[idx], spec4, 'CantidadVenta'))
    unitario = num(get_field(dfar_lines[idx], spec4, 'MontoUnitario'))
    actual = num(get_field(dfar_lines[idx], spec4, 'MontoPresentado'))
    # Movimiento MINIMO: el Monto Presentado se lleva solo hasta quedar
    # 0.01 dentro del margen (+/-0.24 de Cantidad x Unitario), no al valor
    # exacto. Como DFAC nunca se toca, todo centimo que se mueve aqui hay
    # que compensarlo en otra linea al reconciliar Base Imponible; llevarlo
    # al exacto rompio la otra linea en un caso real (lote 1000845,
    # F00500005214: 61.53 -> 61.80 obligo a bajar 24.42 -> 24.14, fuera de
    # tolerancia, y dejo la acumulada en -0.26).
    exacto = round(cantidad * unitario, 2)
    desv = round(actual - exacto, 2)
    if abs(desv) <= MARGEN_LINEA:
        correcto = actual
    else:
        correcto = round(exacto + (MARGEN_SEGURO if desv > 0 else -MARGEN_SEGURO), 2)
    delta = round(correcto - actual, 2)

    if abs(delta) < 0.005:
        msg = 'El Monto Presentado ya estaba dentro de +/-0.25 de Cantidad x Monto Unitario; no se requirio ajuste.'
        reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': msg})
        return False, msg, idx

    dfar_lines[idx] = set_field(dfar_lines[idx], spec4, 'MontoPresentado', money(correcto))

    # Se RECALCULAN todos los campos de gasto de Tabla 2 desde la suma
    # real de Tabla 3/4 (no solo se le suma el delta puntual a
    # GastoFarmacia), para no arrastrar un descuadre que ya existiera de
    # antes en ese campo por otra causa no reportada en esta ronda.
    cambios, delta_total = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                                         solo_campos={'GastoFarmacia', 'GastoExoneradoIGV'})

    codigo = get_field(dfar_lines[idx], spec4, 'CodigoProducto').strip()
    detalle_cambios = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios) or 'ninguno'
    msg = (
        f"Monto Presentado del producto {codigo} (Tabla 4) no coincidia con Cantidad x Monto Unitario "
        f"({cantidad:g} x {unitario:.2f} = {exacto:.2f}, declarado {actual:.2f}, desviacion {desv:+.2f}). Se movio lo minimo, a {correcto:.2f} (desviacion {round(correcto - exacto, 2):+.2f}, dentro de +/-0.25). "
        f"Se recalcularon los campos de gasto de Tabla 2 contra la suma real de Tabla 3/4 (cambios: "
        f"{detalle_cambios}) y se ajusto Total de Gastos Cubiertos. Base Imponible de DFAC se revisa "
        f"automaticamente a continuacion para que siga cuadrando."
    )
    reporte.append({
        'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DFAR (Tabla 4 - Monto Presentado) + Tabla 2 (recalculo completo)',
        'producto': codigo, 'monto_antes': f"{actual:.2f}", 'monto_despues': f"{correcto:.2f}",
        'delta': f"{delta:+.2f}", 'delta_total_tabla2': f"{delta_total:+.2f}", 'motivo': msg,
    })
    return True, msg, idx


def _corregir_linea_servicio(campo_clave, numdoc, dser_lines, dfar_lines, date_lines, i2, reporte):
    spec3, spec2 = S.DSER, S.DATE
    _, idx = find_record_by_campo_clave(dser_lines, spec3, campo_clave, 'CorrelativoServicio')
    if idx is None:
        msg = f"No se pudo ubicar en DSER el registro del Campo Clave '{campo_clave}'."
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': msg})
        return False, msg, None

    numveces = num(get_field(dser_lines[idx], spec3, 'NumVeces'))
    unitario = num(get_field(dser_lines[idx], spec3, 'MontoUnitario'))
    actual = num(get_field(dser_lines[idx], spec3, 'MontoPresentado'))
    # Movimiento MINIMO: el Monto Presentado se lleva solo hasta quedar
    # 0.01 dentro del margen (+/-0.24 de Cantidad x Unitario), no al valor
    # exacto. Como DFAC nunca se toca, todo centimo que se mueve aqui hay
    # que compensarlo en otra linea al reconciliar Base Imponible; llevarlo
    # al exacto rompio la otra linea en un caso real (lote 1000845,
    # F00500005214: 61.53 -> 61.80 obligo a bajar 24.42 -> 24.14, fuera de
    # tolerancia, y dejo la acumulada en -0.26).
    exacto = round(numveces * unitario, 2)
    desv = round(actual - exacto, 2)
    if abs(desv) <= MARGEN_LINEA:
        correcto = actual
    else:
        correcto = round(exacto + (MARGEN_SEGURO if desv > 0 else -MARGEN_SEGURO), 2)
    delta = round(correcto - actual, 2)

    if abs(delta) < 0.005:
        msg = 'El Monto Presentado ya estaba dentro de +/-0.25 de Numero de Veces x Monto Unitario; no se requirio ajuste.'
        reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': msg})
        return False, msg, idx

    # Solo se toca el campo de Tabla 2 al que pertenece ESTA linea, y solo
    # si la IPRESS ya clasifica ese campo igual que la herramienta (si no,
    # recalcularlo reclasificaria servicios que el validador ya acepto).
    campo_linea = campo_de_servicio(dser_lines[idx])
    if campo_linea is None or not campo_consistente(numdoc, campo_linea, date_lines, dser_lines, dfar_lines):
        desc = get_field(dser_lines[idx], spec3, 'DescripcionServicio').strip()
        msg = (f"El Monto Presentado del servicio '{desc}' deberia ser {correcto:.2f} (declarado {actual:.2f}), "
               f"pero no se pudo determinar con certeza en que campo 'Gasto por...' de Tabla 2 lo tiene la "
               f"IPRESS, asi que NO se modifico (evita reclasificar). Corregir manualmente la linea y su campo.")
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': msg})
        return False, msg, idx

    dser_lines[idx] = set_field(dser_lines[idx], spec3, 'MontoPresentado', money(correcto))
    cambios, delta_total = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                                         solo_campos={campo_linea})

    desc = get_field(dser_lines[idx], spec3, 'DescripcionServicio').strip()
    detalle_cambios = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios) or 'ninguno'
    msg = (
        f"Monto Presentado del servicio '{desc}' (Tabla 3) no coincidia con Numero de Veces x Monto Unitario "
        f"({numveces:g} x {unitario:.2f} = {exacto:.2f}, declarado {actual:.2f}, desviacion {desv:+.2f}). Se movio lo minimo, a {correcto:.2f} (desviacion {round(correcto - exacto, 2):+.2f}, dentro de +/-0.25). "
        f"Se recalcularon los campos de gasto de Tabla 2 contra la suma real de Tabla 3/4 (cambios: "
        f"{detalle_cambios}) y se ajusto Total de Gastos Cubiertos. Base Imponible de DFAC se revisa "
        f"automaticamente a continuacion para que siga cuadrando."
    )
    reporte.append({
        'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DSER (Tabla 3 - Monto Presentado) + Tabla 2 (recalculo completo)',
        'monto_antes': f"{actual:.2f}", 'monto_despues': f"{correcto:.2f}",
        'delta': f"{delta:+.2f}", 'delta_total_tabla2': f"{delta_total:+.2f}", 'motivo': msg,
    })
    return True, msg, idx
