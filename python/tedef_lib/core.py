# -*- coding: utf-8 -*-
"""
core.py
Funcion central `run()` que orquesta todo el proceso de correccion:

  1. Carga el ZIP del lote (DFAC/DATE/DSER/DFAR/DDIA + lo que no se reconozca).
  2. Carga el Excel de errores de SUSALUD/IAFAS.
  3. Carga el catalogo GTIN (opcional, pero necesario para el error de
     codigo de producto).
  4. Aplica, en este orden:
       a) Correccion de orden de diagnosticos (DDIA) - siempre, no depende
          del Excel de errores (es un chequeo estructural).
       b) Correccion de Base Imponible (Tabla 1) via ajuste en Tabla 4/3
          y Tabla 2 - basada en las filas del Excel de errores.
       c) Correccion de codigos GTIN en Tabla 4 - basada en las filas del
          Excel de errores. Si un codigo no existe en el catalogo, se
          pregunta DE FORMA INTERACTIVA (preguntar_texto/elegir_opcion,
          provistas por la interfaz CLI o grafica) que medicamento es, y
          se busca/confirma el codigo correcto en el momento.
  5. Arma el reporte Excel de cambios/pendientes/trazabilidad.
  6. Devuelve el ZIP de salida (bytes) + el reporte Excel (bytes) + un
     resumen en texto para mostrar al usuario.
"""
from . import specs as S
from .loaders import (LoteTramas, load_error_report, load_catalog,
                       load_cie10_catalog, load_nomenclador_catalog)
from .fixedwidth import get_field, num, set_field, money
from .matcher import find_single_record
from .fix_diagnosticos import fix_diagnosticos_orden
from .fix_gastos_tabla2 import fix_gastos_tabla2
from .fix_base_imponible import fix_base_imponible, fix_base_imponible_for_numdoc
from .fix_monto_exonerado import fix_monto_exonerado, fix_monto_exonerado_for_numdoc
from .fix_tolerancia_monto import fix_tolerancia_monto, PRECIOS_UNITARIOS_CONFIRMADOS
from .fix_gtin import fix_gtin
from .fix_tolerancia_acumulada import fix_tolerancia_acumulada, desviacion_acumulada, MARGEN as MARGEN_TOL
from .fix_cie10 import fix_cie10
from .fix_nomenclador import fix_nomenclador
from .gastos_calc import (calcular_suma_real, CAMPO_GASTO_MAP, CAMPOS_AMBIGUOS_POR_RUBRO,
                           recalcular_gastos_prestacion, SERVICIOS_BLOQUEADOS, _norm as _norm_servicio,
                           suma_total_real)
from .matcher import lines_for_numdoc
from .reports import build_report_xlsx
from .fix_cantidad_uno import aplicar_cantidad_uno, ajustar_precio_a_monto
from .retirar_facturas import retirar_facturas_con_error_de_codigo, facturas_realmente_retiradas, retirar_facturas_elegidas
from .avisos_codigos import avisar_errores_de_codigo, texto_avisos, agrupar_avisos, LINEAS_PROTEGIDAS
from .verificacion_codigos import resolver_avisos, revisar_codigos_lote, advertencias_catalogos

MAX_PASADAS = 3


def _verificar_lote_completo(lote):
    """Revisa las 4 reglas centrales (Gasto por rubro vs Tabla 3/4, Total
    de Gastos Cubiertos, Base Imponible, Monto Exonerado de IGV) para
    TODAS las prestaciones del lote -no solo las que vinieron en el Excel
    de errores-, para verificar de verdad que la trama queda sin errores
    antes de entregarla, en vez de confiar en que el Excel de errores
    reportaba todo. Devuelve una lista de descripciones de problemas
    residuales (vacia si esta todo bien)."""
    dfac_lines = lote.get_lines('DFAC')
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')
    if not date_lines:
        return []

    numdocs = sorted({get_field(l, S.DATE, 'NumDocPago').strip() for l in date_lines})
    problemas = []
    for numdoc in numdocs:
        i2 = find_single_record(date_lines, S.DATE, numdoc)
        if i2 is None:
            continue

        # NOTA: aqui ya NO se compara cada campo "Gasto por..." contra el
        # mapeo rubro->campo de gastos_calc.py. Ese mapeo es una
        # aproximacion (la IPRESS clasifica por servicio, p.ej. BIOPSIA
        # rubro 10 en Honorarios, y el validador lo acepta), asi que usarlo
        # como regla dura marcaba como "residual" prestaciones correctas y
        # empujaba al barrido a "arreglarlas". Se verifican solo reglas
        # objetivas: la suma de campos, el Total contra la suma real de
        # Tabla 3/4, el campo Exonerado (regla clara: items 'D'), Base
        # Imponible y Monto Exonerado de DFAC.
        campos = [datos[0] for _, datos in CAMPO_GASTO_MAP]
        suma9 = round(sum(num(get_field(date_lines[i2], S.DATE, c)) for c in campos), 2)
        total = num(get_field(date_lines[i2], S.DATE, 'TotalGastosCubiertos'))
        if round(abs(suma9 - total), 2) >= 0.01:
            problemas.append(f"{numdoc}: Total de Gastos Cubiertos declara {total:.2f}, suma de campos {suma9:.2f}")
        real = suma_total_real(numdoc, dser_lines, dfar_lines)
        if round(abs(total - real), 2) >= 0.01:
            problemas.append(f"{numdoc}: Total de Gastos Cubiertos declara {total:.2f}, suma real Tabla 3/4 {real:.2f}")
        exo_real = calcular_suma_real(numdoc, None, True, dser_lines, dfar_lines, 'D',
                                      campo_nombre='GastoExoneradoIGV')
        exo_decl = num(get_field(date_lines[i2], S.DATE, 'GastoExoneradoIGV'))
        if round(abs(exo_real - exo_decl), 2) >= 0.01:
            problemas.append(f"{numdoc}: GastoExoneradoIGV declara {exo_decl:.2f}, suma real {exo_real:.2f}")

        i1 = find_single_record(dfac_lines, S.DFAC, numdoc)
        if i1 is not None:
            base_dfac = num(get_field(dfac_lines[i1], S.DFAC, 'BaseImponible'))
            exo_dfac = num(get_field(dfac_lines[i1], S.DFAC, 'MontoExoneradoIGV'))
            cop_fijo = num(get_field(date_lines[i2], S.DATE, 'CopagoFijoAfecto'))
            cop_var = num(get_field(date_lines[i2], S.DATE, 'CopagoVariableAfecto'))
            exo_t2 = num(get_field(date_lines[i2], S.DATE, 'GastoExoneradoIGV'))
            base_calc = round(total - exo_dfac - cop_fijo - cop_var, 2)
            if round(abs(base_calc - base_dfac), 2) >= 0.01:
                problemas.append(f"{numdoc}: Base Imponible DFAC={base_dfac:.2f} vs formula={base_calc:.2f}")
            if round(abs(exo_t2 - exo_dfac), 2) >= 0.01:
                problemas.append(f"{numdoc}: Monto Exonerado de IGV DFAC={exo_dfac:.2f} vs Tabla 2={exo_t2:.2f}")

        # tolerancia POR LINEA (4030/3030): cada linea dentro de +/-0.25
        for spec, lines, campo_cant, etiqueta in ((S.DSER, dser_lines, 'NumVeces', 'servicio'),
                                                   (S.DFAR, dfar_lines, 'CantidadVenta', 'producto')):
            for i in lines_for_numdoc(lines, spec, numdoc):
                exacto = round(num(get_field(lines[i], spec, campo_cant)) * num(get_field(lines[i], spec, 'MontoUnitario')), 2)
                desv = round(num(get_field(lines[i], spec, 'MontoPresentado')) - exacto, 2)
                if abs(desv) > 0.249 + 1e-9:
                    problemas.append(f"{numdoc}: {etiqueta} linea {i + 1} fuera de tolerancia ({desv:+.2f})")
        acum = desviacion_acumulada(numdoc, dser_lines, dfar_lines)
        if abs(acum) > MARGEN_TOL + 1e-9:
            problemas.append(f"{numdoc}: tolerancia acumulada Tabla 3/4 {acum:+.2f} fuera de +/-{MARGEN_TOL:.2f}")

    return problemas


def run(zip_bytes, errores_path_or_bytes, catalogo_path_or_bytes=None,
        cie10_path_or_bytes=None, nomenclador_path_or_bytes=None,
        preguntar_texto=None, elegir_opcion=None, modo_codigos='avisar', retirar_facturas_codigo=None,
        reenvio=False, previos=None, retirar_facturas=None, cantidad_uno=False):
    """
    catalogo_path_or_bytes: catalogo GTIN (DS 024-2005-SA), para el error
        de codigo de producto de farmacia.
    cie10_path_or_bytes: catalogo CIE10, para errores de diagnostico
        (Tabla 2 y Tabla 7) por codigo inactivo/invalido.
    nomenclador_path_or_bytes: Nomenclador de Procedimientos y Servicios
        de la IPRESS, para el error de Codigo de Clasificacion (Tabla 3).
    preguntar_texto(mensaje) -> str o None
        Usado para preguntar datos adicionales (que medicamento/diagnostico
        es) cuando un codigo no esta en el catalogo correspondiente. Si no
        se provee, esos casos quedan directamente en 'pendientes'.
    elegir_opcion(mensaje, opciones: list[str]) -> indice (int) o None
        Usado para que el usuario elija, de una lista de coincidencias
        encontradas en el catalogo, cual es la correcta.
    modo_codigos: que hacer con los errores de CODIGO (medicamento 4028,
        procedimiento 3029, CIE10 2065/7012):
          'avisar'   (por defecto) NO se tocan ni se retira la factura; solo
                     se avisa que factura es (consola/ventana + hoja
                     "AVISOS de codigos"). El resto de errores de esa
                     factura si se corrige.
          'retirar'  se saca la factura del lote (solo 4028/3029).
          'corregir' se intenta corregir con los catalogos (comportamiento
                     original: GTIN interactivo, CIE10, nomenclador).
    retirar_facturas_codigo: obsoleto; True equivale a modo_codigos='retirar'.
    reenvio: True cuando se vuelve a subir un lote que la clinica ya arreglo
        (con el mismo Excel de errores): una factura que ya no viene en el ZIP
        cuenta como resuelta (se saco para enviarla aparte).
    retirar_facturas: (modo 'avisar') numeros de factura con aviso de medicamento
        o procedimiento que se sacan del lote antes de corregir (los elige la
        clinica en pantalla). Las de solo CIE10 no se retiran.
    previos: avisos del envio anterior del mismo lote (para saber que codigo
        habia antes cuando el Excel no lo trae).
    """
    LINEAS_PROTEGIDAS.clear()   # nada protegido de una ejecucion anterior
    lote = LoteTramas.from_zip_bytes(zip_bytes)
    error_rows = load_error_report(errores_path_or_bytes)

    # estado por defecto de cada fila del Excel de errores; los modulos de
    # correccion lo sobreescriben mas abajo si la reconocen y procesan
    for row in error_rows:
        row['_estado'] = 'No reconocido'
        row['_accion'] = 'Este tipo de error todavia no esta soportado por esta herramienta (revisar manualmente).'

    # Facturas con error de CODIGO (4028 medicamento GTIN / 3029
    # procedimiento del nomenclador): se retiran del lote ANTES de
    # corregir nada, para que el resto se pueda enviar ya. Sus filas del
    # Excel quedan marcadas y no pasan a los modulos de correccion.
    if retirar_facturas_codigo is True:
        modo_codigos = 'retirar'
    if modo_codigos not in ('avisar', 'retirar', 'corregir'):
        raise ValueError(f"modo_codigos invalido: {modo_codigos!r} (usar 'avisar', 'retirar' o 'corregir')")
    error_rows_todas = error_rows
    retiradas, avisos, avisos_resueltos = [], [], []
    lote_numero = next((str(r.get('lote') or '').strip() for r in error_rows if r.get('lote')), '')
    if modo_codigos == 'retirar':
        retiradas = retirar_facturas_con_error_de_codigo(lote, error_rows, lote_numero)
        error_rows = [r for r in error_rows if not r.get('_retirada')]
    elif modo_codigos == 'avisar':
        # errores de codigo (medicamento/procedimiento/CIE10): no se tocan,
        # solo se avisa. Las filas salen de la lista de trabajo para que
        # ningun modulo (GTIN, CIE10, nomenclador) las modifique.
        avisos = agrupar_avisos(avisar_errores_de_codigo(lote, error_rows, lote_numero))
        # si la trama YA trae el codigo cambiado (lote arreglado y vuelto a
        # subir), ese aviso esta resuelto: no se avisa de nuevo
        avisos, avisos_resueltos = resolver_avisos(avisos, lote, error_rows, reenvio=reenvio, previos=previos)
        if retirar_facturas:
            retiradas, avisos = retirar_facturas_elegidas(lote, error_rows, avisos, retirar_facturas, lote_numero)
        error_rows = [r for r in error_rows if not r.get('_aviso_codigo') and not r.get('_retirada')]
    # revisar TODOS los codigos del lote contra los catalogos (GTIN / CIE10),
    # no solo los que trae el Excel: lo que no este activo se avisa antes de enviar
    advertencias_cat = []
    if modo_codigos != 'corregir':
        advertencias_cat = advertencias_catalogos(avisos, lote)
        avisos = avisos + revisar_codigos_lote(lote, avisos + avisos_resueltos)

    catalogo, by_code = ([], {})
    if catalogo_path_or_bytes:
        catalogo, by_code = load_catalog(catalogo_path_or_bytes)

    catalogo_cie10, by_code_cie10 = ([], {})
    if cie10_path_or_bytes:
        catalogo_cie10, by_code_cie10 = load_cie10_catalog(cie10_path_or_bytes)

    catalogo_nomenclador = []
    if nomenclador_path_or_bytes:
        catalogo_nomenclador = load_nomenclador_catalog(nomenclador_path_or_bytes)

    cambios = []
    pendientes = []

    dfac_lines = lote.get_lines('DFAC')
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')

    # a1) Precios unitarios CONFIRMADOS (ver PRECIOS_UNITARIOS_CONFIRMADOS
    # en fix_tolerancia_monto.py): se aplican de forma PROACTIVA a
    # cualquier producto de farmacia del lote que los tenga, sin importar
    # si el Excel de errores de ESTA ronda trae o no un error explicito
    # para esa linea. Esto es necesario porque un precio confirmado puede
    # quedar "agazapado" en un archivo -llego asi porque una ronda
    # ANTERIOR ya lo habia tocado (p.ej. al reconciliar Base Imponible) y
    # el Excel de errores de esta ronda especifica no vuelve a mencionar
    # esa linea, aunque siga necesitando la correccion de precio. Solo se
    # toca el Monto Unitario (la referencia), nunca el Monto Presentado
    # (lo realmente cobrado) ni nada de DFAC.
    for i in range(len(dfar_lines)):
        codigo = get_field(dfar_lines[i], S.DFAR, 'CodigoProducto').strip()
        numdoc_linea = get_field(dfar_lines[i], S.DFAR, 'NumDocPago').strip()
        clave = (numdoc_linea, codigo)
        if clave not in PRECIOS_UNITARIOS_CONFIRMADOS:
            continue
        precio_correcto = PRECIOS_UNITARIOS_CONFIRMADOS[clave]
        precio_actual = num(get_field(dfar_lines[i], S.DFAR, 'MontoUnitario'))
        if abs(precio_actual - precio_correcto) < 0.005:
            continue
        dfar_lines[i] = set_field(dfar_lines[i], S.DFAR, 'MontoUnitario', money(precio_correcto))
        msg = (
            f"Barrido proactivo de precios confirmados: se corrigio el Monto Unitario del producto "
            f"{codigo} (Tabla 4) de {precio_actual:.2f} a {precio_correcto:.2f} -precio confirmado "
            f"previamente por el usuario-, sin tocar el Monto Presentado ni el DFAC."
        )
        cambios.append({'ok': True, 'numdoc': numdoc_linea, 'tabla_ajustada': 'DFAR (barrido proactivo de precios)',
                         'motivo': msg})

    # a) Orden de diagnosticos (siempre se revisa, es autodetectable)
    total_ddia_corregidos = fix_diagnosticos_orden(lote, cambios)

    # a2-b2) Bloque de gastos/Base Imponible/Monto Exonerado/tolerancia:
    # se corre en un BUCLE de hasta MAX_PASADAS veces, porque corregir una
    # cosa puede cambiar las condiciones para otra (p.ej. corregir un
    # campo "Gasto por..." cambia el residual de Base Imponible, y
    # corregir Base Imponible puede a su vez requerir otro ajuste de
    # tolerancia). Despues de CADA pasada se hace una verificacion
    # exhaustiva de TODO el lote (no solo las prestaciones que trajo el
    # Excel de errores) contra las 4 reglas centrales; si ya no queda
    # ningun problema, se corta ahi mismo -no hace falta agotar las 3
    # pasadas. Si despues de MAX_PASADAS todavia queda algo, se anota
    # explicitamente en el resumen para que quede claro que se intento a
    # fondo y no que se dejo pasar por alto.
    pasadas_realizadas = 0
    problemas_verificacion = []
    for pasada in range(1, MAX_PASADAS + 1):
        pasadas_realizadas = pasada
        fix_gastos_tabla2(lote, error_rows, cambios, pendientes=pendientes)
        fix_base_imponible(lote, error_rows, cambios, pendientes=pendientes)
        fix_monto_exonerado(lote, error_rows, cambios, pendientes=pendientes)
        fix_tolerancia_monto(lote, error_rows, cambios, pendientes=pendientes)

        # BARRIDO PROACTIVO: ademas de lo que trae el Excel de errores, se
        # recalculan los campos de gasto de TODAS las prestaciones del
        # lote -no solo las mencionadas en el Excel-, porque el Excel de
        # errores de una sola validacion no siempre trae TODOS los
        # problemas reales del lote (algunos se descubren recien en la
        # siguiente validacion de la IAFAS). recalcular_gastos_prestacion
        # ya es seguro/idempotente para prestaciones que estan bien (no
        # cambia nada), asi que barrer todas no tiene costo de riesgo,
        # solo evita que un problema real quede sin tocar por no haber
        # sido reportado todavia. Esto fue justamente lo que paso con un
        # descuadre real de una polisomnografia (rubro NO ambiguo) que el
        # Excel de errores de esta ronda no incluia.
        numdocs_todos = sorted({get_field(l, S.DATE, 'NumDocPago').strip() for l in date_lines})
        for numdoc in numdocs_todos:
            # solo_si_descuadrado=True: una prestacion que NO vino en el
            # Excel de errores y que ya cuadra (suma de campos = Total =
            # suma real de Tabla 3/4) se respeta tal cual; su clasificacion
            # por campo ya fue aceptada por el validador.
            cambios_barrido, _delta = recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines,
                                                                   solo_si_descuadrado=True)
            if cambios_barrido:
                detalle = '; '.join(f"{c}: {a:.2f} -> {d:.2f}" for c, a, d in cambios_barrido)
                msg = (
                    f"Barrido proactivo (no vino en el Excel de errores de esta ronda): se recalcularon "
                    f"campos de gasto de Tabla 2 contra la suma real de Tabla 3/4 (cambios: {detalle})."
                )
                cambios.append({'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DATE (barrido proactivo)',
                                 'motivo': msg})
            # Base Imponible y Monto Exonerado de IGV se revisan para
            # TODA prestacion, no solo las que tuvieron cambios de gasto
            # arriba -un descuadre de redondeo en Base Imponible puede
            # existir de forma independiente (p.ej. quedar en 0.01 tras
            # una correccion de tolerancia de otra ronda) sin que ningun
            # campo "Gasto por..." este mal clasificado.
            fix_monto_exonerado_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines,
                                            cambios, pendientes=pendientes)
            fix_base_imponible_for_numdoc(numdoc, dfac_lines, date_lines, dser_lines, dfar_lines,
                                           cambios, pendientes=pendientes)

        # tolerancia ACUMULADA por prestacion (3105/4105). Va DESPUES de
        # Base Imponible porque esos ajustes mueven Monto Presentado; este
        # modulo solo toca Monto Unitario, asi que no afecta los totales.
        fix_tolerancia_acumulada(lote, error_rows, cambios, pendientes=pendientes)

        problemas_verificacion = _verificar_lote_completo(lote)
        if not problemas_verificacion:
            break

    # Paso por defecto: lineas que siguen fuera de tolerancia porque su precio
    # unitario no reproduce el monto presentado (que ya no se puede mover).
    if any('fuera de tolerancia' in p or 'tolerancia acumulada' in p for p in problemas_verificacion):
        if ajustar_precio_a_monto(lote, cambios):
            problemas_verificacion = _verificar_lote_completo(lote)

    # Opcion 'cantidad 1 x monto' (apagada por defecto): solo para lineas que
    # tras TODAS las correcciones siguen fuera de tolerancia por linea.
    if cantidad_uno and any('fuera de tolerancia' in p or 'tolerancia acumulada' in p
                            for p in problemas_verificacion):
        aplicar_cantidad_uno(lote, cambios)
        problemas_verificacion = _verificar_lote_completo(lote)

    # c) Codigos GTIN de Tabla 4 (interactivo si hay catalogo)
    if catalogo_path_or_bytes:
        fix_gtin(lote, error_rows, catalogo, by_code, cambios, pendientes,
                 preguntar_texto=preguntar_texto, elegir_opcion=elegir_opcion)
    else:
        from .fixedwidth import extract_numdoc
        for row in error_rows:
            tabla_txt = (row.get('tabla') or '').lower()
            campo_txt = (row.get('campo') or '').lower()
            if 'farmacia' in tabla_txt and ('codigo de producto' in campo_txt or 'código de producto' in campo_txt):
                row['_estado'] = 'Reconocido: Codigo de producto GTIN (Tabla 4)'
                row['_accion'] = (
                    'No se cargo el catalogo GTIN (DS 024-2005-SA) en esta ejecucion: no fue posible '
                    'validar ni corregir este codigo. Vuelve a ejecutar adjuntando el catalogo.'
                )
                pendientes.append({
                    'numdoc': extract_numdoc(row.get('campo_clave', '')),
                    'codigo_invalido': (row.get('valor_observado') or ''),
                    'candidatos': 'No se cargo el catalogo GTIN: no fue posible validar/corregir este codigo.',
                })

    # d) Codigos CIE10 de diagnostico (Tabla 2 y Tabla 7) + Diagnostico
    #    Asociado huerfano de Tabla 3/4 (coError 3104). Este ULTIMO caso
    #    NO necesita el catalogo CIE10 (no valida si el codigo es
    #    correcto, solo si sigue apuntando a un diagnostico vigente de
    #    Tabla 2), asi que fix_cie10 SIEMPRE se llama; si no hay catalogo
    #    cargado, internamente se limita a avisar que falta para los
    #    casos que si lo necesitan.
    fix_cie10(lote, error_rows, catalogo_cie10, by_code_cie10, cambios, pendientes,
              preguntar_texto=preguntar_texto, elegir_opcion=elegir_opcion)

    # e) Codigo de Clasificacion de Procedimiento/Servicio (Nomenclador,
    #    Tabla 3). Se llama SIEMPRE (no solo si hay catalogo cargado):
    #    CODIGOS_CLASIFICACION_CONFIRMADOS (correcciones confirmadas
    #    directamente por el usuario, sin necesitar el catalogo completo)
    #    se revisa primero dentro de fix_nomenclador; si no hay catalogo
    #    Y tampoco hay una correccion confirmada para ese caso especifico,
    #    ahi si se avisa que falta el catalogo.
    fix_nomenclador(lote, error_rows, catalogo_nomenclador, cambios, pendientes,
                     preguntar_texto=preguntar_texto, elegir_opcion=elegir_opcion)

    # las filas de tipo "Diagnostico" (orden de Tabla 7) no se resuelven
    # fila por fila cuando no fueron tomadas por fix_cie10 (porque no
    # mencionan CIE10 sino el orden); se anota una referencia clara
    for row in error_rows:
        if row['_estado'] != 'No reconocido':
            continue
        tabla_txt = (row.get('tabla') or '').lower()
        if 'diagnos' in tabla_txt:
            row['_estado'] = 'Reconocido: posible desorden en Tabla 7 (Diagnosticos)'
            if total_ddia_corregidos:
                row['_accion'] = (
                    f'La Tabla 7 (Diagnosticos) se reviso automaticamente de forma completa: se corrigieron '
                    f'{total_ddia_corregidos} prestacion(es) con el orden de diagnosticos alterado. '
                    f'Revisa la hoja "Cambios aplicados" para el detalle.'
                )
            else:
                row['_accion'] = (
                    'La Tabla 7 (Diagnosticos) se reviso automaticamente de forma completa y no se '
                    'encontro ningun problema de orden. Si el error persiste, puede tratarse de otra causa.'
                )

    if problemas_verificacion:
        for p in problemas_verificacion:
            pendientes.append({
                'numdoc': p.split(':')[0].strip(),
                'codigo_invalido': '(verificacion final - residual tras 3 pasadas)',
                'candidatos': p,
            })

    # limpieza de pendientes DESACTUALIZADOS: un pendiente de Base
    # Imponible/Monto Exonerado se pudo haber generado en un paso
    # TEMPRANO de esta misma pasada (p.ej. al procesar la fila del Excel
    # de errores, antes de que el barrido proactivo recalculara los
    # campos de gasto) y haberse resuelto DESPUES, en un paso posterior de
    # la misma pasada, sin que el pendiente original se retirara. Como la
    # verificacion final (problemas_verificacion) ya reconfirma el estado
    # REAL de cada prestacion, cualquier pendiente de Base Imponible/Monto
    # Exonerado cuyo numdoc YA NO aparece ahi se descarta -evita reportar
    # como "pendiente" algo que en realidad ya quedo resuelto.
    numdocs_con_problema_real = {p.split(':')[0].strip() for p in problemas_verificacion}
    pendientes = [
        p for p in pendientes
        if not (
            str(p.get('codigo_invalido') or '').startswith('(Base Imponible')
            or str(p.get('codigo_invalido') or '').startswith('(Monto Exonerado de IGV)')
            # alertas/conflictos de tolerancia anotados a mitad de camino
            # que un paso POSTERIOR (p.ej. tolerancia acumulada) ya
            # resolvio: la verificacion final revisa por linea y acumulada
            or str(p.get('codigo_invalido') or '').startswith('(alerta preventiva')
            or str(p.get('codigo_invalido') or '').startswith('(CONFLICTO')
            or str(p.get('codigo_invalido') or '').startswith('(tolerancia acumulada')
        ) or p.get('numdoc') in numdocs_con_problema_real
    ]

    # dedup: el bucle de hasta 3 pasadas puede volver a encontrar (y
    # reportar) el mismo pendiente en cada pasada si no se resolvio -se
    # deja solo una entrada por combinacion unica.
    vistos = set()
    pendientes_dedup = []
    for p in pendientes:
        clave = (p.get('numdoc'), p.get('codigo_invalido'), p.get('candidatos'))
        if clave in vistos:
            continue
        vistos.add(clave)
        pendientes_dedup.append(p)
    pendientes = pendientes_dedup

    # la hoja "Cambios aplicados" (y el contador del resumen) solo debe
    # mostrar lo que REALMENTE se modifico. Las verificaciones sin efecto
    # ("ya cuadraba / ya coincidia, no se requirio ajuste") se repetian por
    # cada prestacion en cada pasada e inflaban el conteo (p.ej. 85
    # "cambios" cuando solo se habian tocado 3 lineas). Tambien se quitan
    # duplicados exactos entre pasadas.
    vistos_c = set()
    cambios_filtrados = []
    for c in cambios:
        motivo = str(c.get('motivo') or '').lower()
        if c.get('ok') and 'no se requirio' in motivo:
            continue
        clave = (c.get('ok'), c.get('numdoc'), c.get('motivo'))
        if clave in vistos_c:
            continue
        vistos_c.add(clave)
        cambios_filtrados.append(c)
    cambios = cambios_filtrados

    reporte_bytes = build_report_xlsx(
        cambios, pendientes,
        diagnostico_archivos=_diagnostico_archivos(lote),
        errores_reconocidos=_errores_reconocidos(error_rows_todas),
        retiradas=retiradas,
        avisos=avisos,
    )

    extra_files = {'REPORTE_correcciones.xlsx': reporte_bytes}
    zip_salida = lote.to_zip_bytes(extra_files=extra_files)

    total_cambios = len([c for c in cambios if c.get('ok')])
    total_vacios = len([f for f, raw in lote.sin_reconocer.items() if not raw.strip()])
    total_no_reconocidos = len(lote.sin_reconocer) - total_vacios
    total_errores_excel = len(error_rows_todas)
    total_errores_reconocidos = len([r for r in error_rows_todas if r['_estado'] != 'No reconocido'])
    facturas_retiradas = facturas_realmente_retiradas(retiradas)
    facturas_ausentes = sorted({r['factura'] for r in retiradas} - set(facturas_retiradas))
    verificacion_txt = (
        f"Verificacion final (las 4 reglas centrales, en TODAS las prestaciones del lote): "
        f"{'SIN PROBLEMAS' if not problemas_verificacion else f'{len(problemas_verificacion)} residual(es) tras {pasadas_realizadas} pasadas (ver Pendientes)'}\n"
    )
    resumen = (
        f"Pasadas de correccion realizadas: {pasadas_realizadas} de {MAX_PASADAS} "
        f"({'se corto temprano, ya no quedaba nada por corregir' if pasadas_realizadas < MAX_PASADAS else 'se agotaron las 3'})\n"
        f"Errores en el Excel: {total_errores_excel} (reconocidos: {total_errores_reconocidos})\n"
        f"Archivos leidos del ZIP: {len(lote.tablas) + len(lote.sin_reconocer)}\n"
        f"{('Facturas RETIRADAS por error de codigo (4028/3029): ' + str(len(facturas_retiradas)) + (' -> ' + ', '.join(facturas_retiradas) if facturas_retiradas else '') + chr(10)) if (modo_codigos == 'retirar' or retiradas) else ''}"
        f"{'Facturas con error de codigo que YA no venian en el ZIP: ' + ', '.join(facturas_ausentes) + chr(10) if facturas_ausentes else ''}"
        f"Cambios aplicados: {total_cambios}\n"
        f"Pendientes de revision manual: {len(pendientes)}\n"
        f"{verificacion_txt}"
        f"Archivos vacios (tablas sin datos en este lote, normal): {total_vacios}\n"
        f"Archivos NO reconocidos como ninguna tabla (revisar 'Diagnostico de archivos'): {total_no_reconocidos}\n"
    )

    # los avisos van AL FINAL del resumen, bien visibles
    resumen += texto_avisos(avisos)
    for adv in advertencias_cat:
        resumen += f"*** CATALOGO: {adv['texto']}\n"
    if avisos_resueltos:
        resumen += f"Codigos observados que la trama YA trae corregidos: {len(avisos_resueltos)}\n"
        for r in avisos_resueltos:
            resumen += f"   - Factura {r['factura']}: {r.get('detalle_reenvio', '')}\n"

    return {
        'zip_bytes': zip_salida,
        'reporte_bytes': reporte_bytes,
        'cambios': cambios,
        'pendientes': pendientes,
        'errores_reconocidos': error_rows_todas,
        'retiradas': retiradas,
        'avisos': avisos,
        'avisos_resueltos': avisos_resueltos,
        'advertencias_catalogos': advertencias_cat,
        'resumen': resumen,
        'verificacion': problemas_verificacion,
        'pasadas': pasadas_realizadas,
        'lote_numero': lote_numero,
        'modo_codigos': modo_codigos,
        'cantidad_uno': bool(cantidad_uno),
        'facturas_retiradas': facturas_retiradas,
        'lote': lote,
    }


def _errores_reconocidos(error_rows):
    filas = []
    for row in error_rows:
        filas.append({
            'nro': row.get('nro', ''),
            'tabla': row.get('tabla', ''),
            'campo_clave': row.get('campo_clave', ''),
            'campo': row.get('campo', ''),
            'valor_observado': row.get('valor_observado', ''),
            'coerror': row.get('coerror', ''),
            'descripcion_error': row.get('descripcion', ''),
            'estado': row.get('_estado', ''),
            'accion_realizada': row.get('_accion', ''),
        })
    return filas


def _diagnostico_archivos(lote):
    filas = []
    for codigo, entry in lote.tablas.items():
        filas.append({
            'archivo': entry['filename'],
            'tabla_detectada': f"{codigo} ({S.TABLE_SPECS[codigo]['label']})",
            'num_lineas': len(entry['lines']),
            'incluido_en_salida': 'Si (procesado)',
        })
    for filename, raw in lote.sin_reconocer.items():
        if not raw.strip():
            num_lineas = 0
            etiqueta = 'VACIO (tabla sin datos para este lote - normal)'
        else:
            num_lineas = raw.count(b'\n') + (0 if raw.endswith(b'\n') else 1)
            etiqueta = 'NO RECONOCIDO (revisar nombre/formato de este archivo)'
        filas.append({
            'archivo': filename,
            'tabla_detectada': etiqueta,
            'num_lineas': num_lineas,
            'incluido_en_salida': 'Si (copiado sin cambios)',
        })
    return filas
