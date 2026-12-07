# -*- coding: utf-8 -*-
"""
fix_base_imponible.py

Corrige el error tipico "Base Imponible" (campo 22, Tabla 1 / DFAC) que en
la practica NO es un error de formula sino un descuadre de 1-2 centimos
entre lo declarado en DFAC y lo que exige recalcular:

    Base Imponible = T2.TotalGastosCubiertos - T1.MontoExoneradoIGV
                      - (T2.CopagoFijoAfecto + T2.CopagoVariableAfecto)

REGLA DE ORO: la Tabla 1 (DFAC) NUNCA se modifica. En su lugar se ajusta
en 1-2 centimos el producto de mayor monto en la Tabla 4 (DFAR) de esa
prestacion (o, si no hay farmacia, el servicio de mayor monto en la
Tabla 3 / DSER), y se refleja el mismo ajuste en los campos agregados de
la Tabla 2 (DATE), de forma que el calculo bottom-up cuadre exactamente
con el valor que ya está en DFAC.
"""
from . import specs as S
from .fixedwidth import get_field, set_field, num, money
from .matcher import find_single_record, lines_for_numdoc
from .avisos_codigos import linea_protegida
from .gastos_calc import (recalcular_gastos_prestacion, advertir_si_rompe_tolerancia, campos_a_no_tocar,
                           resolver_ambiguos_para_prestacion, _resolucion_individual, campo_consistente)

TOLERANCIA_MAX = 0.249  # margen permitido por la norma para T3/T4 (campo 19/15)

# LIMITE DE SEGURIDAD: un ajuste de Base Imponible mayor a esto YA NO es un
# redondeo de centimos, es sintoma de un problema real de datos (p.ej. un
# campo "Gasto por..." de Tabla 2 que no coincide con la suma real de
# Tabla 3/4 - ver fix_gastos_tabla2.py). Por eso NUNCA se aplica de forma
# automatica un ajuste mayor a este umbral: se deja para revision manual
# en vez de distorsionar una linea real de servicio o farmacia.
UMBRAL_AJUSTE_SEGURO = 1.00

# Mapeo aproximado Rubro de Tabla 3 -> campo de gasto de Tabla 2, usado solo
# como respaldo cuando la prestacion no tiene lineas de farmacia. Debe
# mantenerse EN SINCRONIA con CAMPO_GASTO_MAP de gastos_calc.py (misma
# fuente de verdad, ver la bitacora de evidencia alli para el porque de
# cada rubro, en particular '15' -> Honorarios, no OtrosGastos).
RUBRO_A_CAMPO_GASTO = {
    '01': 'GastoHoteleria', '03': 'GastoHoteleria',
    '02': 'GastoHonorarios', '08': 'GastoHonorarios', '09': 'GastoHonorarios',
    '11': 'GastoHonorarios', '07': 'GastoHonorarios', '12': 'GastoHonorarios',
    '13': 'GastoOdontologico',
    '04': 'GastoLab',
    '06': 'GastoImagenes', '10': 'GastoImagenes',
    '05': 'GastoFarmacia',
    '14': 'GastoProtesis',
    # Sin entrada para '15': es un rubro AMBIGUO (ver RUBROS_AMBIGUOS en
    # gastos_calc.py) que se ha visto usarse tanto para procedimientos
    # (Honorarios) como para estancia/observacion clinica (Hoteleria) en
    # prestaciones reales distintas del mismo establecimiento. Un rubro no
    # listado aqui cae en rubro_a_campo_gasto() -> None, que ya se trata de
    # forma segura (esa linea simplemente no se ofrece como candidata de
    # ajuste de Base Imponible).
    # Sin entrada para OtrosGastos: es una categoria residual sin ningun
    # CodRubro confirmado (ver gastos_calc.py).
}


def rubro_a_campo_gasto(rubro):
    """Traduce un CodRubro de Tabla 3 al campo de gasto correspondiente en
    Tabla 2. Devuelve None (en vez de adivinar 'OtrosGastos') cuando el
    rubro viene vacio/irreconocible, tipico cuando la linea DSER llego mas
    corta de lo normal y el campo CodRubro (posiciones 228-229, casi al
    final del registro) se relleno con espacios en blanco al hacer
    pad_line(). Adivinar en ese caso es lo que causaba que un ajuste
    terminara en el campo de gasto equivocado (rompiendo una sumatoria
    que antes estaba bien) y, si el campo destino estaba en 0.00, que se
    escribiera un monto negativo invalido (coError 2043)."""
    rubro = (rubro or '').strip()
    return RUBRO_A_CAMPO_GASTO.get(rubro)


def _log(reporte, **kw):
    reporte.append(kw)


def fix_base_imponible_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines, reporte,
                                   excluir_dfar=None, excluir_dser=None, pendientes=None):
    """Intenta corregir el descuadre para una factura puntual.
    Devuelve (aplicado: bool, mensaje: str) para poder informar, fila por
    fila del Excel de errores, que se hizo con cada una.

    excluir_dfar / excluir_dser: conjuntos de indices de linea (dentro de
    dfar_lines / dser_lines) que NO se deben usar como compensacion, por
    ejemplo porque acaban de corregirse por otro motivo (tolerancia) y ya
    no conviene volver a tocarlas.
    pendientes: si se provee, los casos que no se pueden ajustar de forma
    segura (descuadre demasiado grande) tambien se agregan aqui.
    """
    excluir_dfar = excluir_dfar or set()
    excluir_dser = excluir_dser or set()
    spec1, spec2, spec3, spec4 = S.DFAC, S.DATE, S.DSER, S.DFAR

    i1 = find_single_record(dfac_lines, spec1, numdoc)
    if i1 is None:
        msg = 'No se encontro la factura en DFAC; no se pudo validar la Base Imponible.'
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        return False, msg

    base_objetivo = num(get_field(dfac_lines[i1], spec1, 'BaseImponible'))
    monto_exonerado_t1 = num(get_field(dfac_lines[i1], spec1, 'MontoExoneradoIGV'))
    igv_actual = num(get_field(dfac_lines[i1], spec1, 'IGV'))
    total_actual = num(get_field(dfac_lines[i1], spec1, 'MontoTotalFacturado'))

    i2 = find_single_record(date_lines, spec2, numdoc)
    if i2 is None:
        msg = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo validar.'
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        return False, msg

    cop_fijo_afecto = num(get_field(date_lines[i2], spec2, 'CopagoFijoAfecto'))
    cop_var_afecto = num(get_field(date_lines[i2], spec2, 'CopagoVariableAfecto'))
    total_cubierto_actual = num(get_field(date_lines[i2], spec2, 'TotalGastosCubiertos'))
    gasto_farmacia_actual = num(get_field(date_lines[i2], spec2, 'GastoFarmacia'))

    total_requerido = round(base_objetivo + monto_exonerado_t1 + cop_fijo_afecto + cop_var_afecto, 2)
    delta = round(total_requerido - total_cubierto_actual, 2)

    if abs(delta) < 0.005:
        msg = 'La Base Imponible ya cuadraba con Tabla 2/3/4; no se requirio ningun ajuste.'
        _log(reporte, numdoc=numdoc, ok=True, motivo=msg)
        return False, msg

    if abs(delta) > UMBRAL_AJUSTE_SEGURO:
        msg = (
            f"Se necesitaria un ajuste de {delta:+.2f} para que la Base Imponible ({base_objetivo:.2f}) "
            f"cuadre con Tabla 2 (Total Gastos Cubiertos actual: {total_cubierto_actual:.2f}, requerido: "
            f"{total_requerido:.2f}). Esto es DEMASIADO GRANDE para ser un redondeo y NO se aplico ningun "
            f"ajuste automatico (podria distorsionar una linea real de servicio o farmacia). Esto suele "
            f"indicar que algun campo 'Gasto por...' de Tabla 2 no coincide con la suma real de Tabla 3/4 "
            f"(revisar tambien si hay un error de ese tipo, p.ej. coError 2104), o que falta un servicio/"
            f"producto. Revisar manualmente antes de reenviar."
        )
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        if pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(Base Imponible)',
                'candidatos': (
                    f"Descuadre de {delta:+.2f} soles - demasiado grande para ajustar automaticamente. "
                    f"Total Gastos Cubiertos actual={total_cubierto_actual:.2f}, requerido={total_requerido:.2f}. "
                    f"Revisar campos 'Gasto por...' de Tabla 2 y si falta algun servicio/producto."
                ),
            })
        return False, msg

    idx_farmacia = [i for i in lines_for_numdoc(dfar_lines, spec4, numdoc) if i not in excluir_dfar
                    and not linea_protegida(numdoc, 'DFAR', get_field(dfar_lines[i], spec4, 'CorrelativoProducto'))]
    if idx_farmacia:
        i_target = _elegir_item_compensacion(dfar_lines, spec4, idx_farmacia, 'CantidadVenta', delta)
        monto_actual = num(get_field(dfar_lines[i_target], spec4, 'MontoPresentado'))
        monto_nuevo = round(monto_actual + delta, 2)
        dfar_lines[i_target] = set_field(dfar_lines[i_target], spec4, 'MontoPresentado', money(monto_nuevo))

        # Recalculo completo real de los campos de gasto de Tabla 2 (no
        # solo incrementar GastoFarmacia por el delta puntual). Total de
        # Gastos Cubiertos queda como lo deja recalcular_gastos_prestacion
        # (suma EXACTA de los 9 campos) - NUNCA se fuerza directamente al
        # valor que pide la Base Imponible, porque si algun campo sigue
        # bloqueado por un rubro ambiguo sin resolver, forzarlo dejaria el
        # Total inconsistente con la suma real (eso causo un coError 2088
        # real: se ajusto una linea cuyo campo destino estaba bloqueado,
        # y el Total se forzo igual, sin que ese campo reflejara el
        # cambio).
        # Solo se recalculan los campos a los que pertenece una linea de
        # farmacia (Farmacia o Exonerado): mover 1-2 centimos en un
        # producto NO es motivo para reclasificar servicios de la
        # prestacion que el validador ya acepto.
        cambios, _delta_total = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                                             solo_campos={'GastoFarmacia', 'GastoExoneradoIGV'})
        total_final = num(get_field(date_lines[i2], spec2, 'TotalGastosCubiertos'))
        gasto_farmacia_despues = num(get_field(date_lines[i2], spec2, 'GastoFarmacia'))

        codigo_prod = get_field(dfar_lines[i_target], spec4, 'CodigoProducto').strip()
        advertir_si_rompe_tolerancia(numdoc, dfar_lines, spec4, i_target, 'CantidadVenta', pendientes,
                                      f"Producto de farmacia {codigo_prod} (Tabla 4, ajustado por Base Imponible)")
        detalle_cambios = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios) or 'ninguno'

        if abs(total_final - total_requerido) >= 0.005:
            # el recalculo NO llego exactamente al valor que pide la Base
            # Imponible -normalmente porque algun campo de gasto sigue
            # bloqueado por un rubro ambiguo sin resolver. No se fuerza el
            # Total: se deja lo que la suma real de Tabla 3/4 dice, y se
            # avisa del residual para que se revise junto con la
            # ambiguedad pendiente.
            msg = (
                f"Se ajusto {delta:+.2f} en el producto de farmacia {codigo_prod} (Tabla 4: {monto_actual:.2f} "
                f"-> {monto_nuevo:.2f}) y se recalcularon los campos de gasto de Tabla 2 (cambios: "
                f"{detalle_cambios}), pero el Total de Gastos Cubiertos resultante ({total_final:.2f}) no "
                f"llega exactamente al valor que pide la Base Imponible de DFAC ({total_requerido:.2f}; "
                f"residual {round(total_requerido - total_final, 2):+.2f}). Esto suele pasar porque algun "
                f"campo de gasto de esta prestacion sigue bloqueado por un rubro ambiguo sin resolver "
                f"(revisar 'Pendientes revision manual'). NO se forzo el Total para no dejarlo inconsistente "
                f"con la suma real de Tabla 3/4."
            )
            _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
            if pendientes is not None:
                pendientes.append({
                    'numdoc': numdoc,
                    'codigo_invalido': '(Base Imponible - residual por campo bloqueado)',
                    'candidatos': msg,
                })
            return False, msg

        msg = (
            f"Base Imponible de DFAC ({base_objetivo:.2f}) NO se modifico. Se ajusto {delta:+.2f} en el "
            f"producto de farmacia {codigo_prod} (Tabla 4: {monto_actual:.2f} -> {monto_nuevo:.2f}) y se "
            f"recalcularon los campos de gasto de Tabla 2 contra la suma real de Tabla 3/4 (cambios: "
            f"{detalle_cambios}), para que el calculo cuadre exactamente con la Base Imponible ya declarada."
        )
        _log(reporte, numdoc=numdoc, ok=True,
             tabla_ajustada='DFAR (Tabla 4 - Farmacia) + Tabla 2 (recalculo completo)',
             producto=codigo_prod,
             monto_antes=f"{monto_actual:.2f}", monto_despues=f"{monto_nuevo:.2f}",
             delta=f"{delta:+.2f}",
             gasto_farmacia_antes=f"{gasto_farmacia_actual:.2f}",
             gasto_farmacia_despues=f"{gasto_farmacia_despues:.2f}",
             total_gastos_antes=f"{total_cubierto_actual:.2f}",
             total_gastos_despues=f"{total_final:.2f}",
             base_imponible_dfac=f"{base_objetivo:.2f}",
             motivo=msg)
        return True, msg

    # --- respaldo: no hay lineas de farmacia disponibles, se ajusta un servicio ---
    idx_servicios_todos = [i for i in lines_for_numdoc(dser_lines, spec3, numdoc) if i not in excluir_dser
                           and not linea_protegida(numdoc, 'DSER', get_field(dser_lines[i], spec3, 'CorrelativoServicio'))]
    if not idx_servicios_todos:
        msg = f'No hay lineas de Farmacia ni de Servicios disponibles para ajustar {delta:+.2f} en esta prestacion. Revisar manualmente.'
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        return False, msg

    # Solo se consideran candidatas las lineas cuyo CodRubro se puede
    # identificar con certeza (ver rubro_a_campo_gasto) Y cuyo ajuste NO
    # deje el campo de gasto de Tabla 2 en negativo (formato invalido,
    # coError 2043). Antes se caia por defecto en 'OtrosGastos' cuando el
    # rubro no se podia leer (linea recortada), lo que rompia la
    # sumatoria de OTRO campo que ya estaba correcto.
    #
    # TAMBIEN se excluye cualquier linea cuyo campo destino este
    # BLOQUEADO por un rubro ambiguo sin resolver (ver campos_a_no_tocar
    # en gastos_calc.py): ajustarla no serviria de nada -Tabla 2 no
    # reflejaria el cambio porque ese campo no se recalcula mientras siga
    # ambiguo- y ademas dejaria el dato crudo de Tabla 3 inconsistente con
    # lo que declara Tabla 2. Esto causo un error real: se ajusto la
    # consulta de una prestacion oftalmologica (rubro '02' -> Honorarios)
    # mientras Honorarios seguia bloqueado por otras lineas de rubro '15'
    # sin resolver, y el Total se forzo igual pero sin que Honorarios
    # reflejara el ajuste -generando un descuadre nuevo (coError 2088).
    resueltos_lote = resolver_ambiguos_para_prestacion(numdoc, date_lines, dser_lines, dfar_lines)
    campos_bloqueados = campos_a_no_tocar(numdoc, dser_lines, resueltos_lote)
    idx_servicios = []
    for i in idx_servicios_todos:
        rubro = get_field(dser_lines[i], spec3, 'CodRubro').strip()
        campo_gasto = rubro_a_campo_gasto(rubro)
        if campo_gasto is None:
            # el rubro solo no alcanza (p.ej. rubro '15', ambiguo por
            # defecto), pero este servicio especifico puede tener una
            # resolucion individual confirmada (ver SERVICIOS_AMBIGUOS_
            # RESUELTOS en gastos_calc.py) que si dice a que campo va.
            campo_gasto = _resolucion_individual(get_field(dser_lines[i], spec3, 'DescripcionServicio'))
        if campo_gasto is None or campo_gasto in campos_bloqueados:
            continue
        # la IPRESS debe clasificar ese campo igual que la herramienta; si
        # no (p.ej. rubro 10 que la clinica pone en Honorarios), ajustar
        # esta linea obligaria a reclasificar -> no es candidata
        if not campo_consistente(numdoc, campo_gasto, date_lines, dser_lines, dfar_lines):
            continue
        gasto_actual_candidato = num(get_field(date_lines[i2], spec2, campo_gasto))
        if round(gasto_actual_candidato + delta, 2) < -0.0001:
            continue
        idx_servicios.append(i)

    if not idx_servicios:
        msg = (
            f"Se necesitaria un ajuste de {delta:+.2f} en un servicio (Tabla 3) para que la Base Imponible "
            f"({base_objetivo:.2f}) cuadre, pero ninguna linea de Servicios disponible tiene un CodRubro "
            f"identificable de forma segura, o el ajuste dejaria un campo de gasto de Tabla 2 en negativo "
            f"(formato invalido). No se aplico ningun ajuste automatico. Revisar manualmente el CodRubro de "
            f"las lineas de esta prestacion (puede venir vacio si la linea llego recortada)."
        )
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        if pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(Base Imponible - respaldo Tabla 3)',
                'candidatos': (
                    f"Descuadre de {delta:+.2f} soles sin candidato seguro en Tabla 3 (CodRubro no "
                    f"identificable o el ajuste produciria un monto negativo). Revisar manualmente."
                ),
            })
        return False, msg

    i_target = _elegir_item_compensacion(dser_lines, spec3, idx_servicios, 'NumVeces', delta)
    monto_actual = num(get_field(dser_lines[i_target], spec3, 'MontoPresentado'))
    monto_nuevo = round(monto_actual + delta, 2)
    dser_lines[i_target] = set_field(dser_lines[i_target], spec3, 'MontoPresentado', money(monto_nuevo))

    rubro = get_field(dser_lines[i_target], spec3, 'CodRubro').strip()
    campo_gasto = rubro_a_campo_gasto(rubro) or _resolucion_individual(
        get_field(dser_lines[i_target], spec3, 'DescripcionServicio'))
    cambios, _delta_total = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                                         solo_campos={campo_gasto, 'GastoExoneradoIGV'})
    total_final = num(get_field(date_lines[i2], spec2, 'TotalGastosCubiertos'))
    advertir_si_rompe_tolerancia(numdoc, dser_lines, spec3, i_target, 'NumVeces', pendientes,
                                  f"Servicio (Tabla 3, campo Tabla2={campo_gasto}, ajustado por Base Imponible)")

    detalle_cambios = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios) or 'ninguno'

    if abs(total_final - total_requerido) >= 0.005:
        msg = (
            f"Se ajusto {delta:+.2f} en un servicio (Tabla 3, campo Tabla2={campo_gasto}: {monto_actual:.2f} "
            f"-> {monto_nuevo:.2f}) y se recalcularon los campos de gasto de Tabla 2 (cambios: "
            f"{detalle_cambios}), pero el Total de Gastos Cubiertos resultante ({total_final:.2f}) no llega "
            f"exactamente al valor que pide la Base Imponible de DFAC ({total_requerido:.2f}; residual "
            f"{round(total_requerido - total_final, 2):+.2f}). Esto suele pasar porque algun campo de gasto "
            f"de esta prestacion sigue bloqueado por un rubro ambiguo sin resolver (revisar 'Pendientes "
            f"revision manual'). NO se forzo el Total para no dejarlo inconsistente con la suma real de "
            f"Tabla 3/4."
        )
        _log(reporte, numdoc=numdoc, ok=False, motivo=msg)
        if pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(Base Imponible - residual por campo bloqueado)',
                'candidatos': msg,
            })
        return False, msg

    msg = (
        f"Base Imponible de DFAC ({base_objetivo:.2f}) NO se modifico. No habia lineas de Farmacia "
        f"disponibles, asi que se ajusto {delta:+.2f} en un servicio (Tabla 3, campo Tabla2={campo_gasto}: "
        f"{monto_actual:.2f} -> {monto_nuevo:.2f}). Se recalcularon los campos de gasto de Tabla 2 contra la "
        f"suma real de Tabla 3/4 (cambios: {detalle_cambios})."
    )
    _log(reporte, numdoc=numdoc, ok=True,
         tabla_ajustada=f'DSER (Tabla 3 - Servicios), campo Tabla2={campo_gasto}',
         monto_antes=f"{monto_actual:.2f}", monto_despues=f"{monto_nuevo:.2f}",
         delta=f"{delta:+.2f}",
         total_gastos_antes=f"{total_cubierto_actual:.2f}",
         total_gastos_despues=f"{total_final:.2f}",
         base_imponible_dfac=f"{base_objetivo:.2f}",
         motivo=msg)
    return True, msg


def _elegir_item_compensacion(lines, spec, indices_candidatos, campo_cantidad, delta):
    """Elige que linea (de indices_candidatos) absorbe el ajuste de `delta`
    (en soles), PRIORIZANDO no exceder la tolerancia +/-0.25 respecto a su
    propia multiplicacion Cantidad x Monto Unitario. Si ninguna candidata
    puede absorberlo sin exceder la tolerancia, se usa la que quede mas
    cerca del limite (mejor esfuerzo)."""
    opciones = []
    for i in indices_candidatos:
        cantidad = num(get_field(lines[i], spec, campo_cantidad))
        unitario = num(get_field(lines[i], spec, 'MontoUnitario'))
        monto_actual = num(get_field(lines[i], spec, 'MontoPresentado'))
        desviacion_actual = monto_actual - cantidad * unitario
        desviacion_nueva = desviacion_actual + delta
        opciones.append((abs(desviacion_nueva), monto_actual, i))

    # primero, las que quedan dentro de tolerancia tras el ajuste; entre
    # esas, se prefiere el monto mas grande (menor variacion relativa)
    dentro_tolerancia = [o for o in opciones if o[0] <= TOLERANCIA_MAX]
    if dentro_tolerancia:
        dentro_tolerancia.sort(key=lambda o: -o[1])
        return dentro_tolerancia[0][2]

    # respaldo: ninguna queda perfecta, se elige la que termine mas cerca
    # del limite de tolerancia (menor desviacion resultante)
    opciones.sort(key=lambda o: o[0])
    return opciones[0][2]


def fix_base_imponible(lote, error_rows, reporte, pendientes=None):
    """Recorre las filas del Excel de errores que correspondan a 'Base
    Imponible' de Tabla 1 y corrige cada una. Marca cada fila procesada
    (row['_estado'] / row['_accion']) para el reporte de trazabilidad."""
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
        if 'base imponible' not in campo_txt:
            continue
        from .fixedwidth import extract_numdoc
        numdoc = extract_numdoc(row.get('campo_clave', ''))
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        row['_estado'] = 'Reconocido: Base Imponible (Tabla 1)'
        if numdoc in resultados_por_numdoc:
            if not row.get('_aplicado'):
                row['_accion'] = resultados_por_numdoc[numdoc]
            continue

        aplicado, msg = fix_base_imponible_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines,
                                                        reporte, pendientes=pendientes)
        resultados_por_numdoc[numdoc] = msg
        # si una pasada ANTERIOR ya aplico la correccion, no se sobrescribe
        # la accion real con "ya cuadraba" en las pasadas siguientes
        if aplicado:
            row['_aplicado'] = True
            row['_accion'] = msg
        elif not row.get('_aplicado'):
            row['_accion'] = msg
