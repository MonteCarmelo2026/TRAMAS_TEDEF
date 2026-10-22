# -*- coding: utf-8 -*-
"""
fix_diagnosticos.py

Corrige el problema tipico de la Tabla 7 (DDIA - diagnosticos) donde, al
tener 10 o mas diagnosticos en una misma prestacion, el sistema de origen
ordena el correlativo como texto en vez de como numero:
    1, 10, 2, 3, 4, 5, 6, 7, 8, 9   (orden alfabetico de "1","10","2",...)
en vez de:
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10   (orden numerico correcto)

El contenido de cada linea (el diagnostico en si) ya es correcto; el unico
problema es el ORDEN FISICO en que quedan escritas dentro del archivo. La
correccion es, por lo tanto, puramente un reordenamiento: agrupar las
lineas por prestacion y reordenarlas por el valor NUMERICO de su propio
correlativo, sin tocar ningun contenido.
"""
from . import specs as S
from .fixedwidth import get_field
from .matcher import lines_for_numdoc  # noqa: F401 (reutilizable si se requiere en el futuro)


def fix_diagnosticos_orden(lote, reporte):
    ddia_lines = lote.get_lines('DDIA')
    if not ddia_lines:
        return
    spec = S.DDIA

    grupos = {}
    orden_grupos = []
    for i, line in enumerate(ddia_lines):
        clave = line[0:38]  # RUC+CodIPRESS+TipoDocPago+NumDocPago+CorrelativoPrestacion
        if clave not in grupos:
            grupos[clave] = []
            orden_grupos.append(clave)
        grupos[clave].append(line)

    nuevas_lineas = []
    total_corregidos = 0
    for clave in orden_grupos:
        grupo = grupos[clave]
        orden_original = [get_field(l, spec, 'CorrelativoDiagnostico').strip() for l in grupo]

        def orden_numerico(l):
            try:
                return int(get_field(l, spec, 'CorrelativoDiagnostico').strip())
            except ValueError:
                return 0

        grupo_ordenado = sorted(grupo, key=orden_numerico)
        orden_nuevo = [get_field(l, spec, 'CorrelativoDiagnostico').strip() for l in grupo_ordenado]

        if orden_nuevo != orden_original and len(grupo) > 1:
            total_corregidos += 1
            numdoc = get_field(grupo[0], spec, 'NumDocPago').strip()
            reporte.append({
                'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DDIA (Tabla 7 - Diagnosticos)',
                'orden_antes': ','.join(orden_original), 'orden_despues': ','.join(orden_nuevo),
                'motivo': 'Se reordenaron los diagnosticos por orden numerico correcto (bug de orden alfabetico con 10+ diagnosticos).'
            })
        nuevas_lineas.extend(grupo_ordenado)

    lote.tablas['DDIA']['lines'] = nuevas_lineas
    return total_corregidos
