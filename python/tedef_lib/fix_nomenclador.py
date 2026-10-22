# -*- coding: utf-8 -*-
"""
fix_nomenclador.py

Corrige el error tipico "Debe corresponder a un codigo del Tipo de
Clasificacion de Procedimiento y/o Servicio del nomenclador segun
catalogo de la IPRESS" (coError 3029, Tabla 3 - Servicios, campo 08
"Codigo de Clasificacion de Procedimiento y/o Servicio").

A diferencia del GTIN de farmacia, aqui la trama YA trae el nombre del
servicio en el propio registro (campo "Descripcion del Servicio"), asi
que la busqueda en el Nomenclador de la IPRESS puede hacerse de forma
automatica: se busca, dentro del nomenclador de ESE mismo RUC, el
codigo activo cuya descripcion coincide mejor con la del servicio.
"""
import re

from . import specs as S
from .fixedwidth import get_field, set_field, extract_numdoc
from .matcher import find_record_by_campo_clave

# Correcciones de Codigo de Clasificacion CONFIRMADAS directamente por el
# usuario (no requieren tener cargado el Nomenclador completo de la
# IPRESS). Clave: (codigo_invalido, descripcion normalizada del servicio)
# -> codigo correcto. Igual que PRECIOS_UNITARIOS_CONFIRMADOS en
# fix_tolerancia_monto.py: solo se agregan cuando el usuario confirma el
# dato real, nunca por adivinanza.
CODIGOS_CLASIFICACION_CONFIRMADOS = {
    # "EXTIRP. DE LESION LOCAL DE PIEL O GLAND. DE PIEL, CICATRIZAL,
    # INFLAMATORIA, CONGENITO, TUMORAL BENIGNA" (RUC 20163652201, CENTRO
    # MEDICO MONTE CARMELO): el codigo declarado 110107 no correspondia a
    # ningun codigo activo del nomenclador de la IPRESS. Confirmado por
    # el usuario con su propio catalogo interno: codigo correcto 252003.
    ('110107', 'extirp.de lesion local de piel o gland. de piel, cicatrizal, inflamato'): '252003',
}


def _norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().upper()


def _tokens(s):
    return set(t for t in re.split(r'[\s,\-./()]+', _norm(s)) if len(t) > 2)


def buscar_en_nomenclador(descripcion, ruc, catalogo):
    """Busca, dentro del nomenclador de ese RUC (activo), el/los codigo(s)
    cuya descripcion (DE_PROCEDIMIENTO) coincide mejor con `descripcion`.
    Devuelve lista de (score, fila) ordenada de mayor a menor.
    """
    tokens = _tokens(descripcion)
    ruc_norm = str(ruc).strip()

    resultados = []
    for fila in catalogo:
        if str(fila.get('CO_RUC', '')).strip() != ruc_norm:
            continue
        if str(fila.get('DE_ESTADO', '')).strip().lower() != 'activo':
            continue
        desc_cat = fila.get('DE_PROCEDIMIENTO') or ''
        desc_cat_norm = _norm(desc_cat)
        score = 0
        if desc_cat_norm == _norm(descripcion):
            score += 20  # coincidencia exacta de descripcion
        score += len(tokens & _tokens(desc_cat))
        if score > 0:
            resultados.append((score, fila))

    resultados.sort(key=lambda x: -x[0])
    return resultados


def _texto_opcion(fila):
    return f"{fila.get('CO_CODIGO')}  -  {fila.get('DE_PROCEDIMIENTO')}  [{fila.get('DE_GRUPO_CONTABLE')}]"


def fix_nomenclador(lote, error_rows, catalogo, reporte, pendientes,
                     preguntar_texto=None, elegir_opcion=None):
    dser_lines = lote.get_lines('DSER')
    spec = S.DSER
    if not dser_lines:
        return

    procesados = set()
    for row in error_rows:
        tabla_txt = (row.get('tabla') or '').lower()
        campo_txt = (row.get('campo') or '').lower()
        if 'servicio' not in tabla_txt and 'procedimiento' not in tabla_txt:
            continue
        if 'clasificaci' not in campo_txt:
            continue

        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave)
        if not numdoc:
            row['_estado'] = 'No reconocido'
            row['_accion'] = 'No se pudo extraer el numero de documento de pago del Campo Clave.'
            continue

        row['_estado'] = 'Reconocido: Codigo de Clasificacion Nomenclador (Tabla 3)'
        if campo_clave in procesados:
            continue
        procesados.add(campo_clave)

        _, idx = find_record_by_campo_clave(dser_lines, spec, campo_clave, 'CorrelativoServicio')
        if idx is None:
            row['_accion'] = f"No se pudo ubicar en DSER el registro del Campo Clave '{campo_clave}'."
            reporte.append({'ok': False, 'numdoc': numdoc, 'motivo': row['_accion']})
            continue

        ruc = get_field(dser_lines[idx], spec, 'RUC').strip()
        codigo_actual = get_field(dser_lines[idx], spec, 'CodClasificacion').strip()
        descripcion_servicio = get_field(dser_lines[idx], spec, 'DescripcionServicio').strip()

        clave_confirmada = (codigo_actual, _norm(descripcion_servicio).lower())
        if clave_confirmada in CODIGOS_CLASIFICACION_CONFIRMADOS:
            codigo_correcto = CODIGOS_CLASIFICACION_CONFIRMADOS[clave_confirmada]
            dser_lines[idx] = set_field(dser_lines[idx], spec, 'CodClasificacion', codigo_correcto, align='left')
            row['_accion'] = (
                f"El codigo {codigo_actual} no correspondia a ningun codigo activo del nomenclador. Se "
                f"reemplazo por {codigo_correcto} -confirmado previamente por el usuario como el codigo "
                f"correcto para este servicio en su propio catalogo interno."
            )
            reporte.append({'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DSER (Codigo de Clasificacion)',
                             'codigo_antes': codigo_actual, 'codigo_despues': codigo_correcto,
                             'motivo': row['_accion']})
            continue

        candidatos = buscar_en_nomenclador(descripcion_servicio, ruc, catalogo)

        if not candidatos:
            row['_accion'] = (
                f"El codigo {codigo_actual} no corresponde al nomenclador de la IPRESS y no se encontro "
                f"ningun codigo activo cuya descripcion coincida con '{descripcion_servicio}'."
            )
            pendientes.append({
                'numdoc': numdoc, 'codigo_invalido': codigo_actual, 'descripcion': descripcion_servicio,
                'candidatos': 'No se encontro ningun candidato en el nomenclador para esta descripcion.',
            })
            continue

        mejor_score, mejor_fila = candidatos[0]
        segundo_score = candidatos[1][0] if len(candidatos) > 1 else -1
        es_unico = mejor_score >= 20 or (mejor_score >= 3 and mejor_score > segundo_score + 2)

        if es_unico and not elegir_opcion:
            # sin interfaz interactiva, se aplica automaticamente solo si
            # la coincidencia es muy clara (exacta o claramente mejor)
            nuevo_codigo = mejor_fila['CO_CODIGO']
            dser_lines[idx] = set_field(dser_lines[idx], spec, 'CodClasificacion', nuevo_codigo, align='left')
            row['_accion'] = (
                f"El codigo {codigo_actual} no correspondia al nomenclador. Se reemplazo automaticamente por "
                f"{nuevo_codigo} ({mejor_fila.get('DE_PROCEDIMIENTO')}), unica coincidencia clara con la "
                f"descripcion del servicio '{descripcion_servicio}'."
            )
            reporte.append({
                'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DSER (Codigo de Clasificacion)',
                'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo,
                'producto': mejor_fila.get('DE_PROCEDIMIENTO'), 'motivo': row['_accion'],
            })
            continue

        if elegir_opcion:
            opciones = [_texto_opcion(f) for _, f in candidatos[:20]]
            idx_elegido = elegir_opcion(
                f"El codigo {codigo_actual} no corresponde al nomenclador de la IPRESS.\n"
                f"Servicio en la trama: '{descripcion_servicio}'\n"
                f"Elige el codigo correcto del nomenclador:",
                opciones
            )
            if idx_elegido is not None:
                nuevo_codigo = candidatos[idx_elegido][1]['CO_CODIGO']
                fila_elegida = candidatos[idx_elegido][1]
                dser_lines[idx] = set_field(dser_lines[idx], spec, 'CodClasificacion', nuevo_codigo, align='left')
                row['_accion'] = (
                    f"El codigo {codigo_actual} no correspondia al nomenclador. El usuario confirmo el "
                    f"reemplazo por {nuevo_codigo} ({fila_elegida.get('DE_PROCEDIMIENTO')})."
                )
                reporte.append({
                    'ok': True, 'numdoc': numdoc, 'tabla_ajustada': 'DSER (Codigo de Clasificacion)',
                    'codigo_antes': codigo_actual, 'codigo_despues': nuevo_codigo,
                    'producto': fila_elegida.get('DE_PROCEDIMIENTO'), 'motivo': row['_accion'],
                })
                continue

        # sin eleccion interactiva confirmada: queda pendiente, con sugerencias
        candidatos_texto = '; '.join(f"{f['CO_CODIGO']} ({f.get('DE_PROCEDIMIENTO')})" for _, f in candidatos[:5])
        row['_accion'] = (
            f"El codigo {codigo_actual} no corresponde al nomenclador de la IPRESS. Sugerencias encontradas "
            f"para '{descripcion_servicio}': {candidatos_texto}. Quedo pendiente de confirmacion manual."
        )
        pendientes.append({
            'numdoc': numdoc, 'codigo_invalido': codigo_actual, 'descripcion': descripcion_servicio,
            'candidatos': candidatos_texto,
        })
