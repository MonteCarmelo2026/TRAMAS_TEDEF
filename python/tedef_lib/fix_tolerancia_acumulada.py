# -*- coding: utf-8 -*-
"""
fix_tolerancia_acumulada.py

Errores 4105 (Farmacia) / 3105 (Servicio):

    "La tolerancia sera ACUMULATIVA por todos los servicios (T3) y
     productos de farmacia (T4) de la prestacion ... y esta no debera
     sobrepasar el margen de +/-0.25."

Es decir, la regla NO es linea por linea: se suma, para TODA la
prestacion, (Monto Presentado - Cantidad x Monto Unitario) de cada linea
de Tabla 3 y Tabla 4, y ese total no debe pasar de +/-0.25. Cada linea
puede estar individualmente bien (p.ej. -0.13, -0.09, -0.05) y la suma
igual pasarse (-0.27). La version anterior de la herramienta solo miraba
la linea reportada y respondia "ya coincidia, no se requirio ajuste",
dejando el error vivo.

Como corregirlo sin romper nada:
  - La suma de Monto Presentado esta fijada por DFAC (Base Imponible), asi
    que NO se toca ningun Monto Presentado ni la Tabla 1/2.
  - La unica palanca es el Monto Unitario (precio de referencia). Se
    ajusta en 0.01 el precio unitario de UNA linea -preferentemente de
    farmacia y con la mayor cantidad, donde 1 centimo mueve mas el
    esperado-, en la direccion que acerca el acumulado a cero,
    verificando que esa linea siga dentro de +/-0.25 por si sola.
  - Si con un ajuste no alcanza, se repite sobre otra linea (maximo una
    vez por linea). Si no hay forma, se reporta en Pendientes.
"""
from . import specs as S
from .fixedwidth import get_field, set_field, num, money
from .matcher import lines_for_numdoc
from .avisos_codigos import linea_protegida

MARGEN = 0.25
MAX_AJUSTES = 5


def _desv_linea(line, spec, campo_cant, unitario=None):
    cant = num(get_field(line, spec, campo_cant))
    unit = num(get_field(line, spec, 'MontoUnitario')) if unitario is None else unitario
    pres = num(get_field(line, spec, 'MontoPresentado'))
    return round(pres - round(cant * unit, 2), 2), cant, unit


def desviacion_acumulada(numdoc, dser_lines, dfar_lines):
    total = 0.0
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        total += _desv_linea(dser_lines[i], S.DSER, 'NumVeces')[0]
    for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
        total += _desv_linea(dfar_lines[i], S.DFAR, 'CantidadVenta')[0]
    return round(total, 2)


def _corregir_numdoc(numdoc, dser_lines, dfar_lines):
    """Devuelve (lista_de_ajustes, acumulado_inicial, acumulado_final)."""
    inicial = desviacion_acumulada(numdoc, dser_lines, dfar_lines)
    acum = inicial
    ajustes = []
    usadas = set()
    while abs(acum) > MARGEN + 1e-9 and len(ajustes) < MAX_AJUSTES:
        # acum < 0 -> se cobro menos que Cantidad x Unitario -> bajar un unitario
        paso = -0.01 if acum < 0 else 0.01
        mejor = None
        for tabla, lines, spec, campo_cant, prioridad in (
                ('DFAR', dfar_lines, S.DFAR, 'CantidadVenta', 0),
                ('DSER', dser_lines, S.DSER, 'NumVeces', 1)):
            for i in lines_for_numdoc(lines, spec, numdoc):
                if (tabla, i) in usadas:
                    continue
                corr = get_field(lines[i], spec, 'CorrelativoProducto' if tabla == 'DFAR' else 'CorrelativoServicio')
                if linea_protegida(numdoc, tabla, corr):
                    continue  # linea con codigo observado: la clinica la tiene que revisar
                desv_vieja, cant, unit = _desv_linea(lines[i], spec, campo_cant)
                nuevo_unit = round(unit + paso, 2)
                if cant <= 0 or nuevo_unit <= 0:
                    continue
                desv_nueva, _, _ = _desv_linea(lines[i], spec, campo_cant, unitario=nuevo_unit)
                if abs(desv_nueva) > MARGEN:
                    continue  # romperia la tolerancia de la propia linea
                acum_nuevo = round(acum - desv_vieja + desv_nueva, 2)
                if abs(acum_nuevo) >= abs(acum):
                    continue
                # criterio: farmacia antes que servicios; luego el que deje
                # el acumulado mas cerca de cero
                clave = (prioridad, abs(acum_nuevo))
                if mejor is None or clave < mejor[0]:
                    mejor = (clave, tabla, lines, spec, i, unit, nuevo_unit, acum_nuevo)
        if mejor is None:
            break
        _, tabla, lines, spec, i, unit, nuevo_unit, acum_nuevo = mejor
        lines[i] = set_field(lines[i], spec, 'MontoUnitario', money(nuevo_unit))
        usadas.add((tabla, i))
        codigo = (get_field(lines[i], spec, 'CodigoProducto') if tabla == 'DFAR'
                  else get_field(lines[i], spec, 'DescripcionServicio')).strip()
        ajustes.append((tabla, codigo, unit, nuevo_unit, acum, acum_nuevo))
        acum = acum_nuevo
    return ajustes, inicial, acum


def fix_tolerancia_acumulada(lote, error_rows, reporte, pendientes=None, todas=True):
    """Revisa la tolerancia ACUMULADA de las prestaciones reportadas con
    4105/3105 y, si todas=True, tambien de TODAS las del lote (una
    correccion de Base Imponible puede empujar otra prestacion fuera del
    margen sin que el Excel de esta ronda lo diga todavia)."""
    date_lines = lote.get_lines('DATE')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')
    if not date_lines:
        return
    from .fixedwidth import extract_numdoc

    filas_por_numdoc = {}
    for row in error_rows:
        campo_txt = (row.get('campo') or '').lower()
        desc = (row.get('descripcion') or '').lower()
        coerror = str(row.get('coerror') or '').strip()
        if coerror in ('4105', '3105') or ('tolerancia' in desc and 'acumulativ' in desc):
            numdoc = extract_numdoc(row.get('campo_clave', ''))
            if numdoc:
                filas_por_numdoc.setdefault(numdoc, []).append(row)

    numdocs = set(filas_por_numdoc)
    if todas:
        numdocs |= {get_field(l, S.DATE, 'NumDocPago').strip() for l in date_lines}

    for numdoc in sorted(numdocs):
        ajustes, inicial, final = _corregir_numdoc(numdoc, dser_lines, dfar_lines)
        filas = filas_por_numdoc.get(numdoc, [])
        if ajustes:
            detalle = '; '.join(
                f"{'producto' if t == 'DFAR' else 'servicio'} {c}: Monto Unitario {u0:.2f} -> {u1:.2f}"
                for t, c, u0, u1, _, _ in ajustes)
            msg = (
                f"Tolerancia ACUMULADA de la prestacion (suma de Monto Presentado - Cantidad x Monto Unitario "
                f"de todas las lineas de Tabla 3 y 4) era {inicial:+.2f}, fuera del margen +/-{MARGEN:.2f}. "
                f"Se ajusto el precio unitario de referencia ({detalle}) y quedo en {final:+.2f}. NO se modifico "
                f"ningun Monto Presentado, ni Tabla 1 ni Tabla 2 (la Base Imponible sigue cuadrando)."
            )
            if not filas:
                msg = 'Barrido proactivo (no vino en el Excel de errores de esta ronda): ' + msg
            for t, c, u0, u1, a0, a1 in ajustes:
                reporte.append({'ok': abs(final) <= MARGEN, 'numdoc': numdoc,
                                'tabla_ajustada': f'{t} (Monto Unitario - tolerancia acumulada)',
                                'producto': c, 'monto_antes': f"{u0:.2f}", 'monto_despues': f"{u1:.2f}",
                                'delta': f"{u1 - u0:+.2f}", 'motivo': msg})
            for row in filas:
                row['_estado'] = 'Reconocido: Tolerancia ACUMULADA (Tabla 3/4)'
                row['_accion'] = msg
                row['_aplicado'] = True
        elif filas and not any(r.get('_aplicado') for r in filas):
            for row in filas:
                row['_estado'] = 'Reconocido: Tolerancia ACUMULADA (Tabla 3/4)'
                row['_accion'] = (f"La tolerancia acumulada de la prestacion es {final:+.2f}, "
                                  f"{'dentro' if abs(final) <= MARGEN else 'FUERA'} del margen +/-{MARGEN:.2f}.")
        if abs(final) > MARGEN + 1e-9 and pendientes is not None:
            pendientes.append({
                'numdoc': numdoc,
                'codigo_invalido': '(tolerancia acumulada 3105/4105)',
                'candidatos': (f"Desviacion acumulada {final:+.2f} fuera de +/-{MARGEN:.2f} y no se encontro un "
                               f"ajuste de 1 centimo en el precio unitario que la resuelva sin romper otra linea. "
                               f"Revisar precios unitarios de la prestacion."),
            })
