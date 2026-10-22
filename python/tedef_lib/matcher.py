# -*- coding: utf-8 -*-
"""
matcher.py
Ubica, dentro de las lineas de una tabla TEDEF, el registro exacto al que
se refiere una fila del Excel de errores (usando el 'Campo Clave' y el
Numero de Documento de Pago extraido de el).
"""
from .fixedwidth import get_field, extract_numdoc


def lines_for_numdoc(lines, spec, numdoc):
    idx = []
    for i, line in enumerate(lines):
        if get_field(line, spec, 'NumDocPago').strip() == numdoc:
            idx.append(i)
    return idx


def find_single_record(lines, spec, numdoc):
    """Para tablas con un solo registro por documento de pago (DFAC, y en la
    practica DATE cuando Cantidad de prestaciones = 1)."""
    idx = lines_for_numdoc(lines, spec, numdoc)
    return idx[0] if len(idx) == 1 else (idx[0] if idx else None)


def find_record_by_campo_clave(lines, spec, campo_clave, item_field):
    """Para tablas con varios registros por documento de pago (DSER, DFAR):
    el Campo Clave trae, pegados sin relleno, el correlativo de la
    prestacion + el correlativo del item (servicio/producto/diagnostico).
    Se prueba, para cada linea candidata del mismo documento, si la
    concatenacion de sus correlativos (sin ceros/espacios) coincide con la
    cola del Campo Clave.
    """
    numdoc = extract_numdoc(campo_clave)
    if numdoc is None:
        return None, None
    idx_candidatos = lines_for_numdoc(lines, spec, numdoc)
    if not idx_candidatos:
        return numdoc, None

    tail = campo_clave.split(numdoc, 1)[-1]
    tail = tail.strip()

    for i in idx_candidatos:
        line = lines[i]
        corr_prest = get_field(line, spec, 'CorrelativoPrestacion').strip()
        corr_item = get_field(line, spec, item_field).strip()
        concat = corr_prest + corr_item
        if concat == tail:
            return numdoc, i

    # fallback: si solo hay un candidato, se usa ese
    if len(idx_candidatos) == 1:
        return numdoc, idx_candidatos[0]
    return numdoc, None
