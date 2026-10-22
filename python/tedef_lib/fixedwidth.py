# -*- coding: utf-8 -*-
"""
fixedwidth.py
Lectura/escritura segura de lineas de ancho fijo (formato TEDEF).
Se trabaja en latin-1 para no romper el ancho de linea con tildes/ñ.
"""
import re

from . import specs as S


def read_lines(raw_bytes):
    """Convierte bytes crudos del archivo en una lista de lineas (sin \\r\\n)."""
    text = raw_bytes.decode('latin-1')
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    # quitar lineas vacias al final del archivo
    while lines and lines[-1].strip() == '':
        lines.pop()
    return lines


def write_lines(lines):
    """Convierte una lista de lineas en bytes listos para escribir a disco.

    IMPORTANTE: se usa \\r\\n (CRLF) COMO SEPARADOR entre lineas, igual que
    los archivos TEDEF originales -no solo \\n-, y SIN un \\r\\n final
    despues de la ultima linea (los archivos originales tampoco lo
    traen). Escribir solo \\n como separador (como se hacia antes) quitaba
    un byte por linea respecto al archivo original; algunos validadores
    (se confirmo con el validador de Pacifico EPS) leen el archivo con
    offsets de byte absolutos en vez de partir por lineas, asi que ese
    byte faltante por linea se iba ACUMULANDO: cada registro quedaba
    corrido un poco mas que el anterior, hasta volverse irreconocible en
    registros avanzados del archivo -exactamente el patron de cientos de
    errores de "posicion inicial y longitud incorrecta" que se veian en
    un rechazo real de Pacifico.
    """
    text = '\r\n'.join(lines)
    return text.encode('latin-1', errors='replace')


def get_field(line, spec, name):
    start, length = spec[name]
    return line[start - 1:start - 1 + length]


def set_field(line, spec, name, new_value, align='right'):
    """Reemplaza un campo dentro de la linea preservando el ancho total."""
    start, length = spec[name]
    s = str(new_value)
    if len(s) > length:
        raise ValueError(
            f"El valor '{s}' ({len(s)} caract.) no cabe en el campo "
            f"'{name}' (ancho {length})."
        )
    if align == 'right':
        s = s.rjust(length)
    else:
        s = s.ljust(length)
    return line[:start - 1] + s + line[start - 1 + length:]


def num(s):
    """Convierte un campo numerico de ancho fijo (con espacios) a float."""
    s = s.strip()
    if s == '':
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def money(x, length=12):
    """Formatea un monto con 2 decimales, punto decimal, alineado a la derecha.

    SEGURIDAD: los campos monetarios de ancho fijo TEDEF NUNCA admiten
    signo negativo (formato exigido: solo digitos 0-9 y punto decimal,
    p.ej. 999999999.99 o 0.00 - ver coError 2043). Si algun modulo de
    correccion intenta escribir un valor negativo (tipico cuando se
    resta un ajuste de un campo que ya estaba en 0.00, por una
    clasificacion de rubro incorrecta), es preferible fallar aqui de
    forma ruidosa a exportar una trama invalida silenciosamente.
    """
    if x < -0.0001:
        raise ValueError(
            f"Intento de escribir un monto negativo ({x:.2f}) en un campo de ancho fijo. "
            f"Los campos monetarios TEDEF no admiten signo (coError 2043). Esto normalmente "
            f"indica que el ajuste se aplico al campo equivocado (revisar clasificacion de "
            f"rubro/CodRubro antes de reintentar)."
        )
    x = max(x, 0.0)
    s = f"{x:.2f}"
    if len(s) > length:
        raise ValueError(f"El monto {s} no cabe en {length} caracteres.")
    return s.rjust(length)


_WORD_RE = re.compile(r'[a-z0-9]+')


def _tokens(filename):
    return set(_WORD_RE.findall(filename.lower()))


def detect_table(filename, first_line):
    """Determina a que tabla TEDEF corresponde un archivo.

    1) Primero por nombre de archivo (tolerante: reconoce el patron como
       palabra dentro del nombre, sin importar mayusculas, guiones,
       numeros de lote pegados, etc.)
    2) Si el nombre no da ninguna pista, por longitud de linea -tolerando
       que venga mas corta por recorte de espacios finales- validado
       ademas con un campo "ancla" (Tipo Documento de Pago) para no
       confundir tablas de longitud parecida.

    Devuelve None si no se reconoce (el archivo se copia igual, sin
    tocarlo, al ZIP de salida).
    """
    tokens = _tokens(filename)
    for code, hints in S.FILENAME_HINTS.items():
        for h in hints:
            if h in tokens or any(h in t for t in tokens):
                return code

    if not first_line:
        return None

    n = len(first_line)
    candidatos = []
    for code, meta in S.TABLE_SPECS.items():
        largo = meta['length']
        if largo - S.TOLERANCIA_LARGO_LINEA <= n <= largo:
            anchor = S.ANCHOR_FIELD.get(code)
            if anchor:
                start, length = anchor
                if len(first_line) >= start - 1 + length:
                    valor = first_line[start - 1:start - 1 + length].strip()
                    if valor in S.VALID_TIPO_DOC_PAGO:
                        candidatos.append((code, n, largo))

    if not candidatos:
        return None
    # se prefiere la coincidencia de largo mas exacta
    candidatos.sort(key=lambda c: abs(c[2] - c[1]))
    return candidatos[0][0]


def pad_line(line, spec_length):
    """Rellena con espacios a la derecha si la linea llego mas corta que
    el largo oficial (recorte de espacios finales en campos opcionales).
    Nunca trunca lineas mas largas (se preserva cualquier informacion
    adicional al final, por si acaso)."""
    if len(line) < spec_length:
        return line.ljust(spec_length)
    return line



def group_key_prestacion(spec, line):
    """Clave de agrupacion por prestacion: RUC+CodIPRESS/CodIPRESS(varname)+TipoDocPago+NumDocPago+CorrelativoPrestacion."""
    ruc_field = 'RUC'
    ipress_field = 'CodIPRESS' if 'CodIPRESS' in spec else 'CodigoIPRESS'
    parts = [
        get_field(line, spec, ruc_field),
        get_field(line, spec, ipress_field),
        get_field(line, spec, 'TipoDocPago'),
        get_field(line, spec, 'NumDocPago'),
        get_field(line, spec, 'CorrelativoPrestacion'),
    ]
    return ''.join(parts)


NUMDOC_RE = re.compile(r'[A-Za-z][A-Za-z0-9]{3}\d{8}')


def extract_numdoc(campo_clave):
    """Extrae el 'Numero de Documento de Pago' (12 caracteres, formato
    XXXX99999999) desde el texto de 'Campo Clave' de un reporte de errores.
    """
    if not campo_clave:
        return None
    m = NUMDOC_RE.search(str(campo_clave))
    return m.group(0) if m else None
