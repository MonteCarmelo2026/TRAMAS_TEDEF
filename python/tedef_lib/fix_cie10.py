# -*- coding: utf-8 -*-
"""
fix_cie10.py

Corrige el error tipico "solo se aceptan codigos CIE10 publicados por la
OMS / a nivel de subcategoria" (coError 2065 en Tabla 2 - Diagnostico
Principal/Segundo/Tercero, y coError 7012 en Tabla 7 - Diagnosticos).
En la practica casi siempre es porque el codigo esta INACTIVO en el
catalogo (o mal escrito) - no porque el diagnostico en si sea invalido.

Flujo:
  1. Se busca el codigo actual en el catalogo CIE10.
  2. Si esta ACTIVO -> no se toca nada (el rechazo debe ser por otra causa).
  3. Si esta INACTIVO (o no existe) -> se buscan alternativas ACTIVAS
     similares: misma categoria (los primeros 3 caracteres, p.ej. "J02"
     de "J02.9") + coincidencia de palabras en la descripcion.
  4. Se muestran las alternativas para que el usuario confirme cual usar
     (nunca se reemplaza un diagnostico clinico sin confirmacion), usando
     los mismos preguntar_texto/elegir_opcion de la interfaz.
"""
import re

from . import specs as S
from .fixedwidth import get_field, set_field, extract_numdoc
from .matcher import find_single_record, find_record_by_campo_clave, lines_for_numdoc

CAMPO_TABLA2 = {
    'primer diagn': 'PrimerDiag',
    'segundo diagn': 'SegundoDiag',
    'tercer diagn': 'TercerDiag',
}


def _norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().upper()


import math
import unicodedata

# Palabras que aparecen en miles de descripciones CIE10 y no dicen nada
# del diagnostico. Antes se contaban igual que "HEMORROIDES", y por eso
# para I84.9 ("Hemorroides no especificadas, sin complicacion") la
# herramienta sugeria E10.9-E14.9 (Diabetes "sin mencion de complicacion").
_STOPWORDS = {
    'SIN', 'CON', 'OTRA', 'OTRAS', 'OTRO', 'OTROS', 'MENCION', 'ESPECIFICADA', 'ESPECIFICADAS',
    'ESPECIFICADO', 'ESPECIFICADOS', 'ESPECIFICACION', 'COMPLICACION', 'COMPLICACIONES', 'TIPO',
    'DEBIDA', 'DEBIDO', 'DEBIDAS', 'DEBIDOS', 'PARTE', 'PARTES', 'SITIO', 'SITIOS', 'CLASIFICADA',
    'CLASIFICADAS', 'CLASIFICADO', 'CLASIFICADOS', 'PARTE', 'LAS', 'LOS', 'DEL', 'POR', 'PARA',
    'QUE', 'NIVEL', 'UNA', 'UNO', 'AGUDA', 'AGUDO', 'CRONICA', 'CRONICO',
}


def _sin_tildes(s):
    return ''.join(c for c in unicodedata.normalize('NFD', str(s or '')) if unicodedata.category(c) != 'Mn')


def _tokens(s):
    toks = set()
    for t in re.split(r'[\s,\-./()]+', _sin_tildes(_norm(s))):
        if len(t) <= 2 or t in _STOPWORDS:
            continue
        toks.add(t[:7])  # raiz simple: HEMORROIDES/HEMORROIDAL -> HEMORRO
    return toks


_IDF_CACHE = {}


def _idf(catalogo):
    """Peso de cada palabra segun lo rara que es en el catalogo: una palabra
    clinica especifica (HEMORRO) pesa mucho mas que una generica."""
    clave = id(catalogo)
    if clave not in _IDF_CACHE:
        df = {}
        for fila in catalogo:
            for t in _tokens(fila.get('DE_DESCRIPCION')):
                df[t] = df.get(t, 0) + 1
        n = max(len(catalogo), 1)
        _IDF_CACHE[clave] = {t: math.log(n / c) for t, c in df.items()}
    return _IDF_CACHE[clave]


def _categoria(codigo):
    c = _norm(codigo).replace(' ', '')
    m = re.match(r'^([A-Z]\d{2})', c)
    return m.group(1) if m else c[:3]


# Recodificaciones OFICIALES de la OMS (actualizacion CIE-10 2016, vigente
# en la version 2019 que exige el validador): el MISMO diagnostico paso a
# tener otro codigo. No es una decision clinica -no cambia el diagnostico-
# asi que se aplica automaticamente, siempre que el codigo nuevo figure
# ACTIVO en el catalogo cargado. Solo se incluyen equivalencias 1 a 1
# (p.ej. I84.2 "internas sin complicacion" NO esta porque la OMS lo
# reparte por GRADO en K64.0-K64.3 y eso si depende del medico).
CIE10_RECODIFICACION_OMS = {
    'I84.9': 'K64.9',  # Hemorroides no especificadas, sin complicacion -> Hemorroides, sin otra especificacion
    'I84.6': 'K64.4',  # Prominencias cutaneas residuales de hemorroides -> Marcas residuales de hemorroides
}


def _buscar_en_by_code(codigo, by_code):
    c = _norm(codigo).replace(' ', '')
    return by_code.get(c) or by_code.get(c.replace('.', '')) or (
        by_code.get(c[:3] + '.' + c[3:]) if len(c) == 4 and '.' not in c else None)


def recodificacion_oms(codigo_actual, by_code):
    """Devuelve el codigo nuevo si codigo_actual tiene una recodificacion
    oficial OMS 1 a 1 y el nuevo esta ACTIVO en el catalogo; si no, None."""
    c = _norm(codigo_actual).replace(' ', '')
    if '.' not in c and len(c) == 4:
        c = c[:3] + '.' + c[3:]
    nuevo = CIE10_RECODIFICACION_OMS.get(c)
    if not nuevo:
        return None
    fila = _buscar_en_by_code(nuevo, by_code)
    if fila is None or str(fila.get('DE_ESTADO', '')).strip().lower() != 'activo':
        return None
    return str(fila.get('CO_CODIGO')).strip()


def buscar_cie10_similares(codigo_actual, catalogo, by_code, descripcion_extra=None, max_resultados=20):
    """Busca codigos CIE10 ACTIVOS parecidos al codigo_actual (inactivo o
    inexistente). Puntaje = coincidencia de palabras clinicas ponderadas
    por rareza (IDF) + bonus por misma categoria. Se exige al menos una
    palabra clinica en comun (o misma categoria) para que un codigo sea
    candidato, y la recodificacion oficial OMS -si existe- va primera.
    """
    fila_actual = _buscar_en_by_code(codigo_actual, by_code)
    descripcion_base = fila_actual.get('DE_DESCRIPCION') if fila_actual else None
    categoria = _categoria(codigo_actual)

    tokens = (_tokens(descripcion_base) if descripcion_base else set()) | \
             (_tokens(descripcion_extra) if descripcion_extra else set())
    idf = _idf(catalogo)
    recod = recodificacion_oms(codigo_actual, by_code)

    resultados = []
    for fila in catalogo:
        if str(fila.get('DE_ESTADO', '')).strip().lower() != 'activo':
            continue
        codigo_cat = str(fila.get('CO_CODIGO', '')).strip()
        if _norm(codigo_cat) == _norm(codigo_actual):
            continue
        comunes = tokens & _tokens(fila.get('DE_DESCRIPCION'))
        misma_cat = _categoria(codigo_cat) == categoria
        if not comunes and not misma_cat and codigo_cat != recod:
            continue
        score = sum(idf.get(t, 0.0) for t in comunes) + (10.0 if misma_cat else 0.0)
        if codigo_cat == recod:
            score += 1000.0
        resultados.append((score, fila))

    resultados.sort(key=lambda x: -x[0])
    return resultados[:max_resultados]


def buscar_cie10_por_descripcion(descripcion, catalogo, max_resultados=20):
    """Busqueda generica solo por texto (cuando no hay nada de donde
    partir: el codigo no existe ni de forma inactiva en el catalogo)."""
    tokens = _tokens(descripcion)
    idf = _idf(catalogo)
    resultados = []
    for fila in catalogo:
        if str(fila.get('DE_ESTADO', '')).strip().lower() != 'activo':
            continue
        comunes = tokens & _tokens(fila.get('DE_DESCRIPCION'))
        if comunes:
            resultados.append((sum(idf.get(t, 0.0) for t in comunes), fila))
    resultados.sort(key=lambda x: -x[0])
    return resultados[:max_resultados]


def _texto_opcion(fila):
    return f"{fila.get('CO_CODIGO')}  -  {fila.get('DE_DESCRIPCION')}"


MANUAL_SENTINEL = '__INGRESAR_MANUALMENTE__'
_TEXTO_OPCION_MANUAL = '✍️  Ingresar manualmente el codigo CIE10 (ya se cual es)'


def _validar_codigo_manual(codigo, by_code, max_len=5):
    """Valida el codigo CIE10 ingresado a mano por el usuario: formato y
    ancho de campo (Tabla 2 / Tabla 7 tienen 5 caracteres). Devuelve
    (codigo_normalizado, estado) donde estado indica si se encontro en el
    catalogo cargado y si esta activo, para dejar constancia clara en el
    reporte de que este codigo NO paso por la busqueda automatica sino
    que fue confirmado directamente por el usuario.

    Acepta tanto la notacion clinica con punto ('J02.9') como la notacion
    sin punto que suele usar el catalogo/campo de ancho fijo ('J029'):
    prueba ambas formas contra el catalogo y usa la que exista, para no
    rechazar un codigo valido solo por el formato en que se escribio."""
    codigo = re.sub(r'\s+', '', str(codigo or '')).upper()
    if not codigo:
        return None, 'vacio'
    if not re.match(r'^[A-Z]\d{2}(\.?\d)?$', codigo):
        return None, 'formato_invalido'

    sin_punto = codigo.replace('.', '')
    if len(sin_punto) > max_len:
        return None, 'no_cabe_en_campo'

    for candidato in (sin_punto, codigo):
        fila = by_code.get(candidato)
        if fila is not None:
            estado = 'activo' if str(fila.get('DE_ESTADO', '')).strip().lower() == 'activo' else 'inactivo'
            return candidato, estado

    # no se encontro en ninguna de las dos formas: se usa sin punto, que
    # es la convencion mas comun para el campo de ancho fijo
    return sin_punto, 'no_encontrado_en_catalogo'


def _pedir_codigo_manual(preguntar_texto, by_code, codigo_actual, contexto_msg):
    """Pregunta el codigo CIE10 directamente (sin buscar por descripcion) y
    lo valida. Si el formato es invalido o no cabe en el campo, se vuelve a
    preguntar; el usuario puede dejar en blanco para cancelar."""
    if not preguntar_texto:
        return None, None
    while True:
        texto = preguntar_texto(
            f"Ingreso manual de codigo CIE10 para reemplazar '{codigo_actual}'.\n{contexto_msg}\n\n"
            f"Escribe el codigo CIE10 (formato ej. J029 o J02.9). Deja en blanco para cancelar."
        )
        if not texto or not texto.strip():
            return None, None
        codigo, estado = _validar_codigo_manual(texto, by_code)
        if estado in ('formato_invalido', 'no_cabe_en_campo'):
            # se vuelve a preguntar en vez de aceptar un valor que de
            # todas formas la trama rechazaria por formato
            continue
        return codigo, estado


def _texto_estado_manual(estado):
    return {
        'recodificacion_oms': ('recodificacion OFICIAL de la OMS (actualizacion CIE-10 2016): es el mismo '
                               'diagnostico con su codigo vigente, confirmado ACTIVO en el catalogo cargado'),
        'activo': 'confirmado ACTIVO en el catalogo CIE10 cargado',
        'inactivo': 'el usuario lo ingreso manualmente, pero el catalogo cargado lo marca como INACTIVO; verificar antes de reenviar',
        'no_encontrado_en_catalogo': 'el usuario lo ingreso manualmente; no se encontro en el catalogo CIE10 cargado (puede ser un codigo mas nuevo que el catalogo, o un error de tipeo) - verificar antes de reenviar',
    }.get(estado, estado)


def _resolver_codigo(codigo_actual, catalogo, by_code, preguntar_texto, elegir_opcion, contexto_msg):
    """Devuelve (nuevo_codigo, candidatos, estado_manual).
    estado_manual es None si el codigo se eligio de la lista de
    candidatos automaticos, o el estado de validacion ('activo',
    'inactivo', 'no_encontrado_en_catalogo') si el usuario lo ingreso
    manualmente, o 'recodificacion_oms' si se aplico una equivalencia
    oficial OMS 1 a 1 (ver CIE10_RECODIFICACION_OMS) sin preguntar."""
    recod = recodificacion_oms(codigo_actual, by_code)
    if recod:
        return recod, [], 'recodificacion_oms'

    candidatos = buscar_cie10_similares(codigo_actual, catalogo, by_code)

    if not candidatos and preguntar_texto:
        descripcion = preguntar_texto(
            f"El codigo CIE10 '{codigo_actual}' esta inactivo o no se encontro en el catalogo.\n\n"
            f"{contexto_msg}\n\n¿Cual es el diagnostico? (nombre de la enfermedad/condicion, o deja en "
            f"blanco si prefieres ingresar el codigo CIE10 directamente en el siguiente paso)"
        )
        if descripcion:
            candidatos = buscar_cie10_por_descripcion(descripcion, catalogo)

    # Si hay una forma de elegir de una lista, SIEMPRE se ofrece tambien
    # la opcion de ingresar el codigo manualmente (al final de la lista),
    # por si el usuario ya sabe cual es el codigo correcto y no necesita
    # (o no confia en) la busqueda automatica.
    if elegir_opcion:
        opciones = [_texto_opcion(f) for _, f in candidatos] + [_TEXTO_OPCION_MANUAL]
        idx = elegir_opcion(
            f"El codigo CIE10 '{codigo_actual}' esta inactivo o no se encontro en el catalogo.\n"
            f"{contexto_msg}\nElige el codigo activo correcto, o ingresa uno manualmente:",
            opciones
        )
        if idx is None:
            return None, candidatos, None
        if idx == len(candidatos):  # eligio "ingresar manualmente"
            codigo, estado = _pedir_codigo_manual(preguntar_texto, by_code, codigo_actual, contexto_msg)
            if codigo is None:
                return None, candidatos, None
            return codigo, candidatos, estado
        return candidatos[idx][1]['CO_CODIGO'], candidatos, None

    # Sin interfaz de lista (elegir_opcion no disponible): si al menos hay
    # como pedir texto, se ofrece el ingreso manual directo como unica via.
    if preguntar_texto:
        codigo, estado = _pedir_codigo_manual(preguntar_texto, by_code, codigo_actual, contexto_msg)
        if codigo is not None:
            return codigo, candidatos, estado

    return None, candidatos, None


def fix_cie10(lote, error_rows, catalogo, by_code, reporte, pendientes,
              preguntar_texto=None, elegir_opcion=None):
    date_lines = lote.get_lines('DATE')
    ddia_lines = lote.get_lines('DDIA')
    dser_lines = lote.get_lines('DSER')
    dfar_lines = lote.get_lines('DFAR')

    procesados = set()
    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = (row.get('campo') or '').lower()
        descripcion_error = (row.get('descripcion') or '').lower()

        es_diagnostico_asociado = 'diagnostico asociado' in campo_txt or 'diagnóstico asociado' in campo_txt
        es_cie10 = 'cie10' in campo_txt or 'cie10' in descripcion_error or 'diagn' in campo_txt
        # 'Correlativo del diagnostico' (coError 7100) es un error de ORDEN de
        # Tabla 7, no de codigo CIE10: lo resuelve fix_diagnosticos_orden.
        if 'correlativo' in campo_txt and 'diagn' in campo_txt:
            continue
        if not es_cie10 and not es_diagnostico_asociado:
            continue

        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave)
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        if campo_clave in procesados:
            continue
        procesados.add(campo_clave)

        # coError 3104 ("Diagnostico Asociado" de Tabla 3/Servicio o Tabla
        # 4/Farmacia no corresponde a ningun diagnostico de Tabla 2): esto
        # NO requiere el catalogo CIE10 -no es un codigo invalido, es una
        # referencia que quedo desactualizada-, asi que se maneja aparte,
        # SIEMPRE (tenga o no catalogo cargado). Es tipicamente lo que
        # queda cuando Tabla 2/7 ya se corrigieron en una ejecucion
        # anterior y solo sobrevive el error de Tabla 3/4 en esta ronda.
        if es_diagnostico_asociado and ('servicio' in tabla_txt or 'farmacia' in tabla_txt):
            _fix_diag_asociado_huerfano(row, numdoc, campo_clave, tabla_txt, date_lines, dser_lines,
                                         dfar_lines, reporte, pendientes)
            continue

        if not es_cie10:
            continue

        if 'atenci' in tabla_txt or 'prestaci' in tabla_txt or 'general' in tabla_txt:
            aplicado = _fix_diag_tabla2(row, numdoc, campo_txt, date_lines, dser_lines, dfar_lines,
                                        catalogo, by_code, reporte, pendientes, preguntar_texto, elegir_opcion)
        elif 'diagnos' in tabla_txt:
            aplicado = _fix_diag_tabla7(row, numdoc, campo_clave, ddia_lines, dser_lines, dfar_lines,
                                        catalogo, by_code, reporte, pendientes, preguntar_texto, elegir_opcion)
        else:
            row['_estado'] = 'No reconocido'
            row['_accion'] = f"Error de CIE10 en una tabla no reconocida ('{row.get('tabla')}')."


def _fix_diag_asociado_huerfano(row, numdoc, campo_clave, tabla_txt, date_lines, dser_lines, dfar_lines,
                                 reporte, pendientes):
    """Corrige coError 3104 cuando llega SOLO (sin el error de Tabla 2/7
    que lo origino, tipicamente porque esa parte ya se corrigio en una
    ejecucion anterior): el campo 'Diagnostico Asociado' de una linea de
    Tabla 3 (DSER) o Tabla 4 (DFAR) queda apuntando a un codigo que ya NO
    es ninguno de los 3 diagnosticos vigentes de Tabla 2 para esa
    prestacion.

    No hace falta el catalogo CIE10 aqui: no se trata de validar si el
    codigo es correcto clinicamente, sino de que la referencia vuelva a
    apuntar a un diagnostico que SI existe en Tabla 2. Si Tabla 2 tiene un
    solo diagnostico declarado, la correccion es directa (debe ser ese).
    Si tiene varios y ninguno coincide con el codigo actual, no se puede
    adivinar cual corresponde -> queda pendiente de confirmacion manual.
    """
    row['_estado'] = 'Reconocido: Diagnostico Asociado huerfano (Tabla 3/4, coError 3104)'
    es_farmacia = 'farmacia' in tabla_txt
    spec_item = S.DFAR if es_farmacia else S.DSER
    lines_item = dfar_lines if es_farmacia else dser_lines
    item_field = 'CorrelativoProducto' if es_farmacia else 'CorrelativoServicio'
    nombre_tabla = 'Tabla 4 (Farmacia)' if es_farmacia else 'Tabla 3 (Servicios)'

    _, idx = find_record_by_campo_clave(lines_item, spec_item, campo_clave, item_field)
    if idx is None:
        row['_accion'] = f"No se pudo ubicar en {nombre_tabla} el registro del Campo Clave '{campo_clave}'."
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
        return

    i2 = find_single_record(date_lines, S.DATE, numdoc)
    if i2 is None:
        row['_accion'] = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo corregir.'
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
        return

    codigo_actual = get_field(lines_item[idx], spec_item, 'DiagnosticoAsociado').strip()
    diags_t2 = [
        get_field(date_lines[i2], S.DATE, campo).strip()
        for campo in ('PrimerDiag', 'SegundoDiag', 'TercerDiag')
    ]
    diags_t2_no_vacios = [d for d in diags_t2 if d]

    if codigo_actual in diags_t2_no_vacios:
        row['_accion'] = (
            f"El Diagnostico Asociado '{codigo_actual}' de {nombre_tabla} SI corresponde a un diagnostico "
            f"vigente de Tabla 2; el rechazo debe ser por otra causa."
        )
        reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': row['_accion']})
        return

    if len(diags_t2_no_vacios) == 1:
        nuevo_codigo = diags_t2_no_vacios[0]
        lines_item[idx] = set_field(lines_item[idx], spec_item, 'DiagnosticoAsociado', nuevo_codigo, align='left')
        row['_accion'] = (
            f"El Diagnostico Asociado '{codigo_actual}' de {nombre_tabla} no correspondia a ningun "
            f"diagnostico vigente de Tabla 2 (probablemente Tabla 2/7 ya se corrigieron en una ejecucion "
            f"anterior y esta linea quedo sin actualizar). Tabla 2 solo tiene un diagnostico declarado "
            f"({nuevo_codigo}), asi que se actualizo directamente a ese valor."
        )
        reporte.append({
            'ok': True, 'numdoc': numdoc, 'tabla_ajustada': f'{nombre_tabla} - Diagnostico Asociado',
            'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo, 'motivo': row['_accion'],
        })
        return

    candidatos_texto = ', '.join(diags_t2_no_vacios) if diags_t2_no_vacios else '(Tabla 2 no tiene ningun diagnostico declarado)'
    row['_accion'] = (
        f"El Diagnostico Asociado '{codigo_actual}' de {nombre_tabla} no corresponde a ningun diagnostico "
        f"vigente de Tabla 2, y Tabla 2 tiene mas de un diagnostico declarado ({candidatos_texto}), asi que "
        f"no se puede determinar automaticamente cual de ellos es el correcto para esta linea. Quedo "
        f"pendiente de confirmacion manual."
    )
    reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
    if pendientes is not None:
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': codigo_actual,
            'candidatos': f"Diagnosticos vigentes en Tabla 2 de esta prestacion: {candidatos_texto}.",
        })


def _propagar_diagnostico_asociado(numdoc, codigo_viejo, codigo_nuevo, dser_lines, dfar_lines):
    """Cuando se reemplaza un diagnostico CIE10 en Tabla 2 (Primer/Segundo/
    Tercer Diagnostico), cualquier linea de Tabla 3 (DSER) o Tabla 4 (DFAR)
    de esa prestacion cuyo 'Diagnostico Asociado' apuntara al codigo VIEJO
    debe actualizarse al codigo nuevo. Si no se hace, esa linea queda
    apuntando a un diagnostico que ya no existe en Tabla 2, lo que genera
    coError 3104 ("debe corresponder al primer/segundo/tercer diagnostico
    de la Tabla 2 asociados a la prestacion").

    Devuelve la cantidad de lineas actualizadas (Tabla 3 + Tabla 4)."""
    codigo_viejo = (codigo_viejo or '').strip()
    codigo_nuevo = (codigo_nuevo or '').strip()
    if not codigo_viejo or not codigo_nuevo or codigo_viejo == codigo_nuevo:
        return 0

    total = 0
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        if get_field(dser_lines[i], S.DSER, 'DiagnosticoAsociado').strip() == codigo_viejo:
            dser_lines[i] = set_field(dser_lines[i], S.DSER, 'DiagnosticoAsociado', codigo_nuevo, align='left')
            total += 1
    for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
        if get_field(dfar_lines[i], S.DFAR, 'DiagnosticoAsociado').strip() == codigo_viejo:
            dfar_lines[i] = set_field(dfar_lines[i], S.DFAR, 'DiagnosticoAsociado', codigo_nuevo, align='left')
            total += 1
    return total


def _fix_diag_tabla2(row, numdoc, campo_txt, date_lines, dser_lines, dfar_lines, catalogo, by_code,
                      reporte, pendientes, preguntar_texto, elegir_opcion):
    row['_estado'] = 'Reconocido: Diagnostico CIE10 (Tabla 2)'
    if not catalogo and not by_code:
        row['_accion'] = (
            'No se cargo el catalogo CIE10 en esta ejecucion: no fue posible validar ni sugerir un '
            'reemplazo para este codigo. Vuelve a ejecutar adjuntando el catalogo CIE10.'
        )
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': (row.get('valor_observado') or ''),
            'candidatos': 'No se cargo el catalogo CIE10.',
        })
        return False

    campo_tabla2 = None
    for hint, nombre_campo in CAMPO_TABLA2.items():
        if hint in campo_txt:
            campo_tabla2 = nombre_campo
            break
    if campo_tabla2 is None:
        campo_tabla2 = 'PrimerDiag'

    idx = find_single_record(date_lines, S.DATE, numdoc)
    if idx is None:
        row['_accion'] = 'No se encontro la prestacion en DATE (Tabla 2); no se pudo corregir.'
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
        return False

    codigo_actual = get_field(date_lines[idx], S.DATE, campo_tabla2).strip()
    fila_actual = by_code.get(codigo_actual.upper())
    if fila_actual and str(fila_actual.get('DE_ESTADO', '')).strip().lower() == 'activo':
        row['_accion'] = f"El codigo {codigo_actual} SI esta activo en el catalogo CIE10; el rechazo debe ser por otra causa."
        reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': row['_accion']})
        return False

    contexto = f"Factura: {numdoc}   Campo: {campo_tabla2}"
    nuevo_codigo, candidatos, estado_manual = _resolver_codigo(
        codigo_actual, catalogo, by_code, preguntar_texto, elegir_opcion, contexto)

    if nuevo_codigo:
        date_lines[idx] = set_field(date_lines[idx], S.DATE, campo_tabla2, nuevo_codigo, align='left')
        fila = _buscar_en_by_code(nuevo_codigo, by_code) or {}

        # Propagar a Tabla 3/4: cualquier linea de servicio o farmacia de
        # esta prestacion cuyo "Diagnostico Asociado" apuntara al codigo
        # viejo debe actualizarse, o queda apuntando a un diagnostico que
        # ya no existe en Tabla 2 (coError 3104).
        num_propagadas = _propagar_diagnostico_asociado(numdoc, codigo_actual, nuevo_codigo, dser_lines, dfar_lines)
        nota_propagacion = (
            f" Tambien se actualizo el Diagnostico Asociado en {num_propagadas} linea(s) de Tabla 3/4 que "
            f"apuntaban al codigo anterior."
            if num_propagadas else ""
        )

        if estado_manual:
            row['_accion'] = (
                f"El codigo {codigo_actual} (inactivo/invalido) se reemplazo en {campo_tabla2} por "
                f"{nuevo_codigo}"
                f"{' (' + str(fila.get('DE_DESCRIPCION')) + ')' if fila else ''}, "
                f"{'' if estado_manual == 'recodificacion_oms' else 'ingresado manualmente por el usuario '}"
                f"({_texto_estado_manual(estado_manual)}).{nota_propagacion}"
            )
        else:
            row['_accion'] = (
                f"El codigo {codigo_actual} (inactivo/invalido) se reemplazo en {campo_tabla2} por "
                f"{nuevo_codigo} ({fila.get('DE_DESCRIPCION')}).{nota_propagacion}"
            )
        reporte.append({
            'ok': True, 'numdoc': numdoc, 'tabla_ajustada': f'DATE (Tabla 2 - {campo_tabla2})',
            'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo,
            'producto': fila.get('DE_DESCRIPCION'), 'motivo': row['_accion'],
        })
        return True
    else:
        candidatos_texto = '; '.join(f"{f['CO_CODIGO']} ({f.get('DE_DESCRIPCION')})" for _, f in candidatos[:5])
        row['_accion'] = (
            f"El codigo {codigo_actual} esta inactivo/invalido en {campo_tabla2}. "
            f"{'Sugerencias: ' + candidatos_texto if candidatos_texto else 'No se encontraron sugerencias.'} "
            f"Quedo pendiente de confirmacion manual."
        )
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': codigo_actual,
            'candidatos': candidatos_texto or 'Sin sugerencias encontradas.',
        })
        return False


def _fix_diag_tabla7(row, numdoc, campo_clave, ddia_lines, dser_lines, dfar_lines, catalogo, by_code,
                      reporte, pendientes, preguntar_texto, elegir_opcion):
    row['_estado'] = 'Reconocido: Codigo de diagnostico CIE10 (Tabla 7)'
    if not catalogo and not by_code:
        row['_accion'] = (
            'No se cargo el catalogo CIE10 en esta ejecucion: no fue posible validar ni sugerir un '
            'reemplazo para este codigo. Vuelve a ejecutar adjuntando el catalogo CIE10.'
        )
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': (row.get('valor_observado') or ''),
            'candidatos': 'No se cargo el catalogo CIE10.',
        })
        return False

    _, idx = find_record_by_campo_clave(ddia_lines, S.DDIA, campo_clave, 'CorrelativoDiagnostico')
    if idx is None:
        row['_accion'] = f"No se pudo ubicar en DDIA el registro del Campo Clave '{campo_clave}'."
        reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
        return False

    codigo_actual = get_field(ddia_lines[idx], S.DDIA, 'CodigoDiagnostico').strip()
    fila_actual = by_code.get(codigo_actual.upper())
    if fila_actual and str(fila_actual.get('DE_ESTADO', '')).strip().lower() == 'activo':
        row['_accion'] = f"El codigo {codigo_actual} SI esta activo en el catalogo CIE10; el rechazo debe ser por otra causa."
        reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': row['_accion']})
        return False

    contexto = f"Factura: {numdoc}   Tabla 7 (Diagnosticos)"
    nuevo_codigo, candidatos, estado_manual = _resolver_codigo(
        codigo_actual, catalogo, by_code, preguntar_texto, elegir_opcion, contexto)

    if nuevo_codigo:
        ddia_lines[idx] = set_field(ddia_lines[idx], S.DDIA, 'CodigoDiagnostico', nuevo_codigo, align='left')
        fila = _buscar_en_by_code(nuevo_codigo, by_code) or {}

        # Igual que en Tabla 2 (ver _fix_diag_tabla2): cualquier linea de
        # Tabla 3 (DSER) o Tabla 4 (DFAR) de esta prestacion cuyo
        # "Diagnostico Asociado" apuntara al codigo VIEJO debe actualizarse,
        # o queda apuntando a un diagnostico que ya no existe (coError 3104).
        # Se hace aca TAMBIEN (no solo en _fix_diag_tabla2) porque en una
        # ronda de validacion puede llegar solo el error de Tabla 7 (coError
        # 7012) sin el de Tabla 2 -p.ej. si Tabla 2 ya se habia corregido en
        # una ejecucion anterior- y sin esto esa linea quedaba sin propagar.
        num_propagadas = _propagar_diagnostico_asociado(numdoc, codigo_actual, nuevo_codigo, dser_lines, dfar_lines)
        nota_propagacion = (
            f" Tambien se actualizo el Diagnostico Asociado en {num_propagadas} linea(s) de Tabla 3/4 que "
            f"apuntaban al codigo anterior."
            if num_propagadas else ""
        )

        if estado_manual:
            row['_accion'] = (
                f"El codigo {codigo_actual} (inactivo/invalido) se reemplazo en Tabla 7 por "
                f"{nuevo_codigo}"
                f"{' (' + str(fila.get('DE_DESCRIPCION')) + ')' if fila else ''}, "
                f"{'' if estado_manual == 'recodificacion_oms' else 'ingresado manualmente por el usuario '}"
                f"({_texto_estado_manual(estado_manual)}).{nota_propagacion}"
            )
        else:
            row['_accion'] = (
                f"El codigo {codigo_actual} (inactivo/invalido) se reemplazo en Tabla 7 por "
                f"{nuevo_codigo} ({fila.get('DE_DESCRIPCION')}).{nota_propagacion}"
            )
        reporte.append({
            'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DDIA (Tabla 7 - Codigo de diagnostico)',
            'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo,
            'producto': fila.get('DE_DESCRIPCION'), 'motivo': row['_accion'],
        })
        return True
    else:
        candidatos_texto = '; '.join(f"{f['CO_CODIGO']} ({f.get('DE_DESCRIPCION')})" for _, f in candidatos[:5])
        row['_accion'] = (
            f"El codigo {codigo_actual} esta inactivo/invalido en Tabla 7. "
            f"{'Sugerencias: ' + candidatos_texto if candidatos_texto else 'No se encontraron sugerencias.'} "
            f"Quedo pendiente de confirmacion manual."
        )
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': codigo_actual,
            'candidatos': candidatos_texto or 'Sin sugerencias encontradas.',
        })
        return False
