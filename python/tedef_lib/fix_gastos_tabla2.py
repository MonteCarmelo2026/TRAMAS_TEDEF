# -*- coding: utf-8 -*-
"""
fix_gastos_tabla2.py

Corrige la familia de errores donde un campo "Gasto por..." de la Tabla 2
(Caracteristicas generales de la prestacion) NO coincide con la suma real
de los servicios/productos de Tabla 3 (Servicios) y/o Tabla 4 (Farmacia)
que le corresponden por rubro. Ejemplo tipico (coError 2104):

    "38 | Gasto por Examenes auxiliares de laboratorio sin IGV"
    -> debe ser igual a la sumatoria de todos los servicios de rubro
       Laboratorio (Tabla 3 ∑ Montos Presentados - Montos No Cubiertos).

Tambien cubre el campo 42 "Gasto en productos, servicios o medicamentos
exonerados de IGV" (coError 2108), que suma TODOS los rubros de Tabla 3 y
4 marcados como exonerados ('D'), no un rubro especifico.

Tambien reconoce el campo 48 "Total de Gastos Cubiertos sin IGV"
(coError 2088), que debe ser exactamente la suma de los campos 35 a 43 -
recalcular_gastos_prestacion (en gastos_calc.py) ya lo mantiene correcto
como efecto secundario de cualquier recalculo, asi que aqui solo hace
falta reconocer el campo y reportarlo.

ESTA ES LA CAUSA RAIZ mas comun detras de descuadres GRANDES de Base
Imponible (no de 1-2 centimos): si un campo Gasto-por-rubro de Tabla 2
no refleja la suma real, el Total de Gastos Cubiertos tambien queda mal,
y de ahi se arrastra a la Base Imponible. Por eso este modulo corre ANTES
que la reconciliacion de Base Imponible: corrige la causa real primero,
para que cualquier descuadre residual de Base Imponible sea chico y
seguro de ajustar (1-2 centimos), nunca grande.

La logica de calculo/recalculo (compartida con fix_tolerancia_monto.py y
fix_base_imponible.py) vive en gastos_calc.py, para evitar duplicarla y
para no crear una dependencia circular entre estos modulos.

REGLA DE ORO (igual que en el resto del sistema): la Tabla 1 (DFAC)
nunca se modifica.
"""
from . import specs as S
from .fixedwidth import get_field, num, extract_numdoc
from .matcher import find_single_record
from .fix_base_imponible import fix_base_imponible_for_numdoc
from .fix_monto_exonerado import fix_monto_exonerado_for_numdoc
from .gastos_calc import (identificar_campo, calcular_suma_real, recalcular_gastos_prestacion, _norm,
                           campos_a_no_tocar, items_ambiguos_prestacion, items_bloqueados_prestacion,
                           resolver_ambiguos_por_lote, resolver_ambiguos_para_prestacion)


def fix_gastos_tabla2(lote, error_rows, reporte, pendientes=None):
    dfac_lines = lote.get_lines('DFAC')
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')

    if not date_lines:
        return

    # se resuelve UNA vez para todo el lote: busca evidencia de como este
    # establecimiento clasifica cada rubro ambiguo en OTRAS prestaciones
    # del mismo lote (ver resolver_ambiguos_por_lote en gastos_calc.py).
    resueltos_lote = resolver_ambiguos_por_lote(date_lines, dser_lines, dfar_lines)

    numdocs_afectados = set()
    # cache por numdoc: {'cambios': [...], 'detalle': str} - el recalculo
    # completo de una prestacion solo debe correr UNA vez aunque el Excel
    # de errores traiga varias filas "Gasto por..." distintas para la
    # MISMA prestacion (p.ej. coError 2106 y 2108 juntos, algo bastante
    # comun ya que ambos se rompen por la misma causa). Antes, la segunda
    # fila se saltaba por completo (se marcaba 'Reconocido' pero su accion
    # se quedaba con el texto generico por defecto de core.py) - ahora
    # todas las filas de la misma prestacion reciben su propio mensaje,
    # construido a partir de un unico recalculo compartido.
    recalculo_por_numdoc = {}
    # cache por numdoc de los campos bloqueados por rubro ambiguo, para no
    # recalcularlo en cada fila.
    bloqueados_por_numdoc = {}

    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = row.get('campo') or ''
        if 'atenci' not in tabla_txt and 'prestaci' not in tabla_txt and 'general' not in tabla_txt:
            continue
        if 'gasto' not in _norm(campo_txt) and 'total de gastos cubiertos' not in _norm(campo_txt):
            continue

        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave)
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        # coError 2088 (campo 48, Total de Gastos Cubiertos): no esta en
        # CAMPO_GASTO_MAP porque no es un "Gasto por rubro" sino la suma de
        # los 9 que si lo son. recalcular_gastos_prestacion ya lo deja
        # correcto como efecto secundario de cualquier llamada; aqui solo
        # se reconoce el campo y se dispara el mismo recalculo compartido.
        if 'total de gastos cubiertos' in _norm(campo_txt):
            campo_tabla2, incluir_t4 = 'TotalGastosCubiertos', None
        else:
            match = identificar_campo(campo_txt)
            if match is None:
                continue  # tipo de "gasto" que este modulo todavia no reconoce
            campo_tabla2, _rubros, incluir_t4, _exento_flag = match

        row['_estado'] = f'Reconocido: {campo_tabla2} no coincide con Tabla 3/4 (Tabla 2)'

        i2 = find_single_record(date_lines, S.DATE, numdoc)
        if i2 is None:
            row['_accion'] = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo corregir.'
            reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
            continue

        actual = num(get_field(date_lines[i2], S.DATE, campo_tabla2))

        if numdoc not in bloqueados_por_numdoc:
            bloqueados_por_numdoc[numdoc] = campos_a_no_tocar(
                numdoc, dser_lines, resolver_ambiguos_para_prestacion(numdoc, date_lines, dser_lines, dfar_lines))
        bloqueados = bloqueados_por_numdoc[numdoc]

        # OJO: el bloqueo por ambiguedad es POR CAMPO, no por prestacion
        # entera -Farmacia, Laboratorio, etc. no tienen nada que ver con
        # que Honorarios/Hoteleria sean ambiguos en esta prestacion, y
        # bloquearlos tambien rompio un caso real (un ajuste de Farmacia
        # por Base Imponible dejo el Total de Gastos Cubiertos sin
        # actualizar porque el recalculo completo se saltaba entero).
        if campo_tabla2 in bloqueados:
            bloqueados_desc = items_bloqueados_prestacion(numdoc, dser_lines)
            ambiguos = items_ambiguos_prestacion(numdoc, dser_lines)
            if bloqueados_desc:
                row['_accion'] = (
                    f"{campo_tabla2} declara {actual:.2f}, pero esta prestacion tiene un servicio cuya "
                    f"clasificacion ya se intento y fue RECHAZADA por el validador real (no es un caso "
                    f"nuevo): {'; '.join(bloqueados_desc)}. No se modifico {campo_tabla2} para no repetir a "
                    f"ciegas el mismo ajuste que ya se sabe que se rechaza (el resto de campos de esta "
                    f"prestacion SI se corrigen con normalidad). Falta confirmar la clasificacion real de "
                    f"este servicio con la clinica antes de poder cerrarlo."
                )
            else:
                row['_accion'] = (
                    f"{campo_tabla2} declara {actual:.2f}, pero esta prestacion tiene "
                    f"{len(ambiguos)} linea(s) de Tabla 3 con un rubro contable AMBIGUO que esta herramienta "
                    f"no puede clasificar con certeza (se ha visto el mismo codigo usarse tanto para "
                    f"procedimientos como para estancia/observacion clinica en prestaciones distintas): "
                    f"{'; '.join(ambiguos)}. No se modifico {campo_tabla2} para evitar reclasificar mal esa "
                    f"linea (el resto de campos de esta prestacion SI se corrigen con normalidad). Revisar "
                    f"manualmente a que campo de Tabla 2 corresponde cada una segun la naturaleza real del "
                    f"servicio."
                )
            reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
            if pendientes is not None:
                pendientes.append({
                    'numdoc': numdoc,
                    'codigo_invalido': f'(rubro ambiguo/bloqueado - {campo_tabla2} requiere clasificacion manual)',
                    'candidatos': '; '.join(bloqueados_desc) or '; '.join(ambiguos),
                })
            continue

        if numdoc not in recalculo_por_numdoc:
            # primera vez que se ve esta prestacion en esta pasada: se
            # recalculan TODOS los campos de gasto de una sola vez (no
            # solo el que vino en el Excel de errores), por si otro
            # tambien esta desalineado con Tabla 3/4 sin haber sido
            # reportado aun. Los campos bloqueados por ambiguedad se
            # excluyen automaticamente (ver gastos_calc.py); Total de
            # Gastos Cubiertos se recalcula siempre como suma exacta de
            # los 9 campos, incluidos los bloqueados (su valor actual
            # sigue siendo valido para sumar, solo no se reclasifica).
            cambios, delta_total = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines)
            detalle_cambios = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios) or 'ninguno'
            recalculo_por_numdoc[numdoc] = {
                'cambios': {c: (a, d) for c, a, d in cambios},
                'detalle': detalle_cambios,
                'delta_total': delta_total,
            }
            if cambios:
                numdocs_afectados.add(numdoc)

        info = recalculo_por_numdoc[numdoc]
        if campo_tabla2 not in info['cambios']:
            if not row.get('_aplicado'):
                row['_accion'] = f'{campo_tabla2} ya coincidia con la suma real de Tabla 3/4; no se requirio ajuste.'
            continue
        row['_aplicado'] = True

        actual_antes, correcto = info['cambios'][campo_tabla2]
        delta = round(correcto - actual_antes, 2)
        if campo_tabla2 == 'TotalGastosCubiertos':
            row['_accion'] = (
                f"Total de Gastos Cubiertos declaraba {actual_antes:.2f} pero la suma real de los campos "
                f"35 a 43 de Tabla 2 es {correcto:.2f} (diferencia {delta:+.2f}). Se recalcularon todos los "
                f"campos de gasto de esta prestacion contra la suma real de Tabla 3/4 y se actualizo Total "
                f"de Gastos Cubiertos a la suma exacta (cambios: {info['detalle']}). Base Imponible y Monto "
                f"Exonerado de IGV de DFAC se revisan automaticamente a continuacion para el residual (si "
                f"queda alguno)."
            )
        else:
            row['_accion'] = (
                f"{campo_tabla2} declaraba {actual_antes:.2f} pero la suma real de Tabla 3"
                f"{'/4' if incluir_t4 else ''} es {correcto:.2f} (diferencia {delta:+.2f}). Se recalcularon todos "
                f"los campos de gasto de Tabla 2 de esta prestacion contra la suma real de Tabla 3/4 (cambios: "
                f"{info['detalle']}) y se actualizo Total de Gastos Cubiertos. Base Imponible y Monto Exonerado "
                f"de IGV de DFAC se revisan automaticamente a continuacion para el residual (si queda alguno)."
            )
        reporte.append({
            'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DATE (Tabla 2 - recalculo completo de gastos)',
            'monto_antes': f"{actual_antes:.2f}", 'monto_despues': f"{correcto:.2f}",
            'delta': f"{delta:+.2f}", 'delta_total_tabla2': f"{info['delta_total']:+.2f}", 'motivo': row['_accion'],
        })

    # con los campos de Tabla 2 ya corregidos a su suma real, cualquier
    # descuadre de Base Imponible Y de Monto Exonerado de IGV (DFAC campo
    # 17, coError 1101) restante deberia ser chico (redondeo) y se puede
    # reconciliar de forma segura. Se revalidan las DOS reglas -no solo
    # Base Imponible- porque ambas dependen de GastoExoneradoIGV, que es
    # justamente el campo que este modulo acaba de recalcular.
    for numdoc in numdocs_afectados:
        fix_monto_exonerado_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines,
                                        reporte, pendientes=pendientes)
        fix_base_imponible_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines,
                                       reporte, pendientes=pendientes)
