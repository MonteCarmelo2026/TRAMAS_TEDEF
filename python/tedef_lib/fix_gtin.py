# -*- coding: utf-8 -*-
"""
fix_gtin.py

Valida cada codigo de producto GTIN de la Tabla 4 (DFAR) contra el
catalogo oficial (DS 024-2005-SA). Si un codigo no existe en el catalogo,
se resuelve DE FORMA INTERACTIVA en el momento: se le pregunta al usuario
"el codigo XXXXXXXXXXXXX no esta registrado en el catalogo GTIN, ¿que
medicamento es?", se busca en el catalogo con esa descripcion, y se le
muestran las coincidencias encontradas para que elija la correcta (o
cancele y quede pendiente de revision manual).

La interfaz (CLI o ventana grafica) provee dos funciones simples:
  - preguntar_texto(mensaje) -> str o None si el usuario cancela
  - elegir_opcion(mensaje, opciones: list[str]) -> indice (int) o None
Esto mantiene toda la logica de busqueda en el catalogo aqui, y deja que
cada interfaz decida COMO mostrar la pregunta (consola vs. ventana).
"""
import re

from . import specs as S
from .fixedwidth import get_field, set_field, extract_numdoc
from .matcher import find_record_by_campo_clave

FORMAS_CONOCIDAS = [
    'SOLUCION INYECTABLE', 'TABLETA', 'COMPRIMIDO', 'CAPSULA', 'JARABE',
    'SUSPENSION ORAL', 'SOLUCION ORAL', 'GEL', 'CREMA', 'SOLUCION OFTALMICA',
    'COLIRIO', 'SUPOSITORIO', 'PARCHE', 'SOLUCION TOPICA', 'POLVO PARA SOLUCION INYECTABLE',
]

# IMPORTANTE: los patrones compuestos (mg/3 mL) deben probarse ANTES que los
# simples (mg) porque una alternancia regex toma la primera opcion que
# encaje en esa posicion, no la mas larga.
CONCENTRACION_RE = re.compile(
    r'(\d+(?:[.,]\d+)?\s?MG\s?/\s?\d+(?:[.,]\d+)?\s?ML'
    r'|\d+(?:[.,]\d+)?\s?MG\s?/\s?ML'
    r'|\d+(?:[.,]\d+)?\s?MCG'
    r'|\d+(?:[.,]\d+)?\s?MG'
    r'|\d+(?:[.,]\d+)?\s?G\b'
    r'|\d+(?:[.,]\d+)?\s?%'
    r'|\d+(?:[.,]\d+)?\s?UI)',
    re.IGNORECASE
)
ENVASE_RE = re.compile(r'X\s?(\d+)\b', re.IGNORECASE)


def _norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().upper()


def buscar_en_catalogo(descripcion, catalogo):
    """Busca en el catalogo candidatos que encajen con la descripcion libre
    del producto. Devuelve una lista de (score, fila) ordenada de mayor a
    menor score.

    El principio activo (palabra antes de la concentracion) es un FILTRO
    OBLIGATORIO: una fila solo se considera candidata si su Denominacion
    Comun o Nombre lo contiene. Esto evita falsos positivos como confundir
    "DICLOFENACO 75mg/3mL" con cualquier otro medicamento que tambien
    exista en presentacion de "75 mg".
    """
    desc = _norm(descripcion)

    conc_match = CONCENTRACION_RE.search(desc)
    conc_compact = None
    texto_antes_conc = desc
    if conc_match:
        conc_compact = _norm(conc_match.group(1)).replace(' ', '')
        texto_antes_conc = desc[:conc_match.start()].strip()

    principio_tokens = [t for t in re.split(r'[\s,\-]+', texto_antes_conc) if len(t) > 3]
    principio_esperado = principio_tokens[-1] if principio_tokens else None

    tokens = [t for t in re.split(r'[\s,\-]+', desc) if len(t) > 2]

    envase_match = ENVASE_RE.search(desc)
    envase = envase_match.group(1) if envase_match else None

    forma_detectada = None
    for f in FORMAS_CONOCIDAS:
        if f in desc:
            forma_detectada = f
            break

    resultados = []
    for fila in catalogo:
        if str(fila.get('DE_ESTADO', '')).strip().lower() != 'activo':
            continue
        nombre = _norm(fila.get('DE_NOMBRE'))
        dcc = _norm(fila.get('DE_DENOMINACION_COMUN'))

        if principio_esperado and (principio_esperado not in dcc and principio_esperado not in nombre):
            continue

        conc_cat = _norm(fila.get('DE_CONCENTRACION')).replace(' ', '')
        forma_cat = _norm(fila.get('DE_FORMA_FARMACEUTICA'))
        forma_simp_cat = _norm(fila.get('DE_FORMA_FARMACEUTICA_SIMP'))
        envase_cat = str(fila.get('NU_UNIDAD_ENVASE') or '').strip()

        score = 4  # ya paso el filtro obligatorio de principio activo
        texto_producto = f"{nombre} {dcc}"
        for t in tokens:
            if t in texto_producto:
                score += 1

        if conc_compact and conc_compact == conc_cat:
            score += 6
        if forma_detectada and (forma_detectada in forma_cat or forma_detectada in forma_simp_cat):
            score += 3
        if envase and envase == envase_cat:
            score += 3

        resultados.append((score, fila))

    resultados.sort(key=lambda x: -x[0])
    return resultados


def _texto_opcion(fila):
    partes = [
        fila.get('DE_NOMBRE') or '',
        f"({fila.get('DE_LABORATORIO') or ''}, {fila.get('DE_PAIS') or ''})",
        fila.get('DE_CONCENTRACION') or '',
        fila.get('DE_FORMA_FARMACEUTICA') or '',
        f"x{fila.get('NU_UNIDAD_ENVASE') or ''}" if fila.get('NU_UNIDAD_ENVASE') else '',
        f"[GTIN {fila.get('_codigo')}]",
    ]
    return '  '.join(p for p in partes if p)


def resolver_codigo_faltante_interactivo(contexto, catalogo, preguntar_texto, elegir_opcion, max_opciones=20):
    """Flujo interactivo completo para un codigo de producto invalido:
    1) Se pregunta que medicamento es (nombre, concentracion, forma,
       presentacion).
    2) Se busca en el catalogo.
    3) Se muestran las coincidencias para que el usuario elija.
    Devuelve (codigo_elegido, descripcion_usada) o (None, descripcion_usada)
    si el usuario cancela en cualquier paso.
    """
    mensaje = (
        f"El codigo {contexto['codigo_invalido']} no esta registrado en el catalogo GTIN.\n\n"
        f"Factura: {contexto['numdoc']}   Monto unitario: S/ {contexto.get('monto_unitario', '')}   "
        f"Cantidad: {contexto.get('cantidad', '')}\n\n"
        f"¿Que medicamento es? (nombre generico, concentracion, forma y presentacion)\n"
        f"Ej: DICLOFENACO 75MG/3ML SOLUCION INYECTABLE CAJA AMP X 10"
    )
    descripcion = preguntar_texto(mensaje)
    if not descripcion or not descripcion.strip():
        return None, ''

    candidatos = buscar_en_catalogo(descripcion, catalogo)
    if not candidatos:
        return None, descripcion

    mejor_score = candidatos[0][0]
    top = [fila for score, fila in candidatos if score >= mejor_score - 2][:max_opciones]
    opciones_texto = [_texto_opcion(f) for f in top]

    idx = elegir_opcion(
        f"Se encontraron {len(top)} coincidencia(s) para '{descripcion}'.\nElige la correcta:",
        opciones_texto
    )
    if idx is None:
        return None, descripcion
    return top[idx]['_codigo'], descripcion


def fix_gtin(lote, error_rows, catalogo, by_code, reporte, pendientes,
             preguntar_texto=None, elegir_opcion=None):
    dfar_lines = lote.get_lines('DFAR')
    spec = S.DFAR
    if not dfar_lines:
        return

    procesados = set()
    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = (row.get('campo') or '').lower()
        if 'farmacia' not in tabla_txt:
            continue
        if 'codigo de producto' not in campo_txt and 'código de producto' not in campo_txt and 'gtin' not in (row.get('descripcion') or '').lower():
            continue

        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave)
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        row['_estado'] = 'Reconocido: Codigo de producto GTIN (Tabla 4)'
        key = campo_clave
        if key in procesados:
            continue
        procesados.add(key)

        idx = _localizar_por_campo_clave(dfar_lines, spec, campo_clave)
        if idx is None:
            row['_accion'] = f"No se pudo ubicar en DFAR el registro del Campo Clave '{campo_clave}'."
            reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
            continue

        codigo_actual = get_field(dfar_lines[idx], spec, 'CodigoProducto').strip()
        if codigo_actual in by_code:
            row['_accion'] = (
                f"El codigo {codigo_actual} SI existe en el catalogo GTIN; el rechazo puede deberse a otra "
                f"causa (registro sanitario vencido, producto dado de baja, etc.). No se modifico nada."
            )
            reporte.append({'ok': True, 'numdoc': numdoc, 'motivo': row['_accion']})
            continue

        corr_prest = get_field(dfar_lines[idx], spec, 'CorrelativoPrestacion').strip()
        corr_prod = get_field(dfar_lines[idx], spec, 'CorrelativoProducto').strip()

        if not preguntar_texto or not elegir_opcion:
            row['_accion'] = (
                f"El codigo {codigo_actual} NO existe en el catalogo GTIN. Esta ejecucion no tiene una "
                f"interfaz interactiva disponible para preguntar que medicamento es."
            )
            pendientes.append({
                'numdoc': numdoc, 'corr_prestacion': corr_prest, 'corr_producto': corr_prod,
                'codigo_invalido': codigo_actual,
                'monto_unitario': get_field(dfar_lines[idx], spec, 'MontoUnitario').strip(),
                'cantidad': get_field(dfar_lines[idx], spec, 'CantidadVenta').strip(),
                'candidatos': '(sin interfaz interactiva disponible)',
            })
            continue

        contexto = {
            'numdoc': numdoc, 'corr_prestacion': corr_prest, 'corr_producto': corr_prod,
            'codigo_invalido': codigo_actual,
            'monto_unitario': get_field(dfar_lines[idx], spec, 'MontoUnitario').strip(),
            'cantidad': get_field(dfar_lines[idx], spec, 'CantidadVenta').strip(),
        }
        nuevo_codigo, descripcion = resolver_codigo_faltante_interactivo(
            contexto, catalogo, preguntar_texto, elegir_opcion
        )

        if nuevo_codigo:
            fila_elegida = by_code.get(nuevo_codigo, {})
            dfar_lines[idx] = set_field(dfar_lines[idx], spec, 'CodigoProducto', nuevo_codigo)
            row['_accion'] = (
                f"El codigo {codigo_actual} NO existia en el catalogo GTIN. El usuario indico que era "
                f"'{descripcion}' y se reemplazo por {nuevo_codigo} "
                f"({fila_elegida.get('DE_NOMBRE')} - {fila_elegida.get('DE_LABORATORIO')})."
            )
            reporte.append({
                'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DFAR (Codigo de producto)',
                'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo,
                'producto': fila_elegida.get('DE_NOMBRE'), 'laboratorio': fila_elegida.get('DE_LABORATORIO'),
                'motivo': row['_accion']
            })
        else:
            motivo_cancelacion = (
                f"con la descripcion '{descripcion}' no se encontro ningun candidato en el catalogo"
                if descripcion else 'el usuario no ingreso una descripcion / cancelo la busqueda'
            )
            row['_accion'] = (
                f"El codigo {codigo_actual} NO existe en el catalogo GTIN. Quedo pendiente: {motivo_cancelacion}."
            )
            pendientes.append({
                'numdoc': numdoc, 'corr_prestacion': corr_prest, 'corr_producto': corr_prod,
                'codigo_invalido': codigo_actual, 'descripcion': descripcion,
                'candidatos': motivo_cancelacion,
            })


def _localizar_por_campo_clave(dfar_lines, spec, campo_clave):
    _, idx = find_record_by_campo_clave(dfar_lines, spec, campo_clave, 'CorrelativoProducto')
    return idx
