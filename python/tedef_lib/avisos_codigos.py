# -*- coding: utf-8 -*-
"""
avisos_codigos.py

Errores de CODIGO que la herramienta NO toca (modo por defecto "avisar"):

  - Codigo de MEDICAMENTO / producto (coError 4028, Tabla 4): GTIN que no
    esta en el catalogo DS 024-2005-SA.
  - Codigo de PROCEDIMIENTO / servicio (coError 3029, Tabla 3): no esta en
    el nomenclador de la IPRESS.
  - Codigo CIE10 de diagnostico (coError 2065 en Tabla 2, 7012 en Tabla 7):
    inactivo o no publicado por la OMS.

Estos casos dependen de una decision de la clinica (que codigo usar, pedir
el alta a TEDEF, rehacer la factura...), asi que la herramienta NO retira
la factura ni cambia el codigo: solo AVISA de que factura se trata, con el
codigo observado y el dato de la trama que lo contiene. Todos los demas
errores de esa misma factura (Base Imponible, tolerancias, etc.) SI se
siguen corrigiendo con normalidad.

El aviso sale en la consola / ventana al terminar y en la hoja
"AVISOS de codigos" del reporte.
"""
import re
import unicodedata

from . import specs as S
from .fixedwidth import get_field, extract_numdoc, num
from .matcher import lines_for_numdoc

TIPOS = {
    'medicamento': 'Codigo de MEDICAMENTO (GTIN) no registrado en el catalogo',
    'procedimiento': 'Codigo de PROCEDIMIENTO no registrado en el nomenclador de la IPRESS',
    'cie10': 'Codigo CIE10 de diagnostico inactivo o no valido (OMS)',
}
# codigo CIE10 a nivel de subcategoria: letra + 2 digitos + opcional .digito/X
# (estricto: "F00500005068" -un numero de factura- NO debe pasar por CIE10)
CIE10_RE = re.compile(r'^[A-Z]\d{2}(\.?[\dX])?$')

# Lineas de la trama con un codigo observado (medicamento/procedimiento):
# los ajustes de centimos (Base Imponible, tolerancia) NO deben caer sobre
# ellas, porque la clinica todavia tiene que revisarlas (puede cambiarlas o
# quitarlas). Se llena en avisar_errores_de_codigo y se reinicia en cada run.
LINEAS_PROTEGIDAS = set()   # (numdoc, 'DSER'|'DFAR', correlativo_int)


def linea_protegida(numdoc, tabla, correlativo):
    try:
        return (numdoc, tabla, int(str(correlativo).strip())) in LINEAS_PROTEGIDAS
    except ValueError:
        return False


_COERROR_TIPO = {'4028': 'medicamento', '3029': 'procedimiento', '2065': 'cie10', '7012': 'cie10'}


def _norm(s):
    s = ''.join(c for c in unicodedata.normalize('NFD', str(s or '')) if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s).strip().lower()


def tipo_error_codigo(row):
    """'medicamento' | 'procedimiento' | 'cie10' | None."""
    coerror = str(row.get('coerror') or '').strip()
    if coerror.endswith('.0'):
        coerror = coerror[:-2]
    if coerror in _COERROR_TIPO:
        return _COERROR_TIPO[coerror]
    tabla, campo, desc = _norm(row.get('tabla')), _norm(row.get('campo')), _norm(row.get('descripcion'))
    if 'diagnostico asociado' in campo:
        return None  # referencia desactualizada (3104): no es un codigo invalido, se sigue corrigiendo
    if 'farmacia' in tabla and 'codigo de producto' in campo:
        return 'medicamento'
    if 'servicio' in tabla and 'codigo de clasificacion' in campo:
        return 'procedimiento'
    if 'cie10' in campo or ('cie10' in desc and 'diagn' in campo):
        return 'cie10'
    return None


def _correlativos(campo_clave, numdoc):
    """Lo que viene despues del NumDocPago en el Campo Clave: correlativo de
    prestacion (1 digito en la practica) + correlativo de linea."""
    resto = str(campo_clave or '').split(numdoc, 1)[-1] if numdoc else ''
    return resto[:1], resto[1:]


_INFO = {}   # datos estructurados de la ultima linea encontrada (para el aviso)


def _detalle_en_trama(lote, tipo, numdoc, campo_clave, valor):
    """Texto con el dato de la trama que corresponde al error, o '' si no se
    encuentra. No modifica nada. Deja en _INFO la tabla, el correlativo y el
    codigo que tiene HOY esa linea (sirve para saber, al reenviar un lote ya
    arreglado, si el codigo observado se cambio)."""
    _INFO.clear()
    _, corr = _correlativos(campo_clave, numdoc)
    try:
        corr_n = int(corr) if corr else None
    except ValueError:
        corr_n = None
    if tipo == 'medicamento':
        lines = lote.get_lines('DFAR')
        for i in lines_for_numdoc(lines, S.DFAR, numdoc):
            l = lines[i]
            c = get_field(l, S.DFAR, 'CorrelativoProducto').strip()
            if (corr_n is not None and c.isdigit() and int(c) == corr_n) or \
                    get_field(l, S.DFAR, 'CodigoProducto').strip() == valor:
                if c.isdigit():
                    LINEAS_PROTEGIDAS.add((numdoc, 'DFAR', int(c)))
                _INFO.update(tabla='DFAR', correlativo=c, codigo_actual=get_field(l, S.DFAR, 'CodigoProducto').strip(),
                             tipo_producto=get_field(l, S.DFAR, 'TipoProducto').strip())
                return valor, (f"Tabla 4, producto {c}: codigo {get_field(l, S.DFAR, 'CodigoProducto').strip()}, "
                        f"{num(get_field(l, S.DFAR, 'CantidadVenta')):g} x "
                        f"{num(get_field(l, S.DFAR, 'MontoUnitario')):.2f} = "
                        f"{num(get_field(l, S.DFAR, 'MontoPresentado')):.2f}")
    elif tipo == 'procedimiento':
        lines = lote.get_lines('DSER')
        for i in lines_for_numdoc(lines, S.DSER, numdoc):
            l = lines[i]
            c = get_field(l, S.DSER, 'CorrelativoServicio').strip()
            if (corr_n is not None and c.isdigit() and int(c) == corr_n) or \
                    get_field(l, S.DSER, 'CodClasificacion').strip() == valor:
                if c.isdigit():
                    LINEAS_PROTEGIDAS.add((numdoc, 'DSER', int(c)))
                _INFO.update(tabla='DSER', correlativo=c, codigo_actual=get_field(l, S.DSER, 'CodClasificacion').strip(),
                             descripcion=get_field(l, S.DSER, 'DescripcionServicio').strip())
                return valor, (f"Tabla 3, servicio {c}: '{get_field(l, S.DSER, 'DescripcionServicio').strip()}' "
                        f"(codigo {get_field(l, S.DSER, 'CodClasificacion').strip()}), "
                        f"S/ {num(get_field(l, S.DSER, 'MontoPresentado')):.2f}")
    elif tipo == 'cie10':
        if not CIE10_RE.match(valor or ''):
            # "Valor Observado" no trae un codigo CIE10 (p.ej. el validador
            # puso el numero de factura): se toma de Tabla 7 por correlativo
            lines = lote.get_lines('DDIA')
            for i in lines_for_numdoc(lines, S.DDIA, numdoc):
                c = get_field(lines[i], S.DDIA, 'CorrelativoDiagnostico').strip()
                if corr_n is not None and c.isdigit() and int(c) == corr_n:
                    valor = get_field(lines[i], S.DDIA, 'CodigoDiagnostico').strip()
                    break
        donde = []
        for codigo_tabla, spec, campos in (('DATE', S.DATE, ('PrimerDiag', 'SegundoDiag', 'TercerDiag')),
                                           ('DDIA', S.DDIA, ('CodigoDiagnostico',))):
            lines = lote.get_lines(codigo_tabla)
            for i in lines_for_numdoc(lines, spec, numdoc):
                for campo in campos:
                    if get_field(lines[i], spec, campo).strip() == valor:
                        donde.append('Tabla 2 ' + campo if codigo_tabla == 'DATE' else 'Tabla 7')
        _INFO.update(tabla='DATE/DDIA', presente=bool(donde), codigo_actual=valor if donde else '')
        if donde:
            return valor, f"Diagnostico {valor} en: {', '.join(sorted(set(donde)))}"
        return valor, ''
    return valor, ''


def avisar_errores_de_codigo(lote, error_rows, lote_numero=''):
    """Marca las filas del Excel con error de codigo como AVISO (no se
    corrigen ni se retira la factura) y devuelve la lista de avisos."""
    LINEAS_PROTEGIDAS.clear()
    avisos = []
    facturas_en_zip = {get_field(l, S.DFAC, 'NumDocPago').strip() for l in lote.get_lines('DFAC')}
    for row in error_rows:
        tipo = tipo_error_codigo(row)
        if not tipo:
            continue
        campo_clave = row.get('campo_clave', '')
        numdoc = extract_numdoc(campo_clave) or ''
        valor = str(row.get('valor_observado') or '').strip()
        valor_excel = valor
        # el validador a veces pone en "Valor Observado" el numero de
        # factura en vez del codigo (visto en Tabla 7): se usa el de la trama
        if numdoc:
            valor, detalle = _detalle_en_trama(lote, tipo, numdoc, campo_clave, valor)
        else:
            detalle = ''
            _INFO.clear()
        trama = dict(_INFO)
        en_zip = numdoc in facturas_en_zip
        aviso = {
            'lote': lote_numero,
            'factura': numdoc,
            'tipo': TIPOS[tipo],
            'codigo_observado': valor,
            'coerror': str(row.get('coerror') or '').replace('.0', ''),
            'nro_linea_excel': row.get('nro_linea') or '',
            'dato_en_trama': detalle or ('(la factura NO viene en este ZIP)' if not en_zip else ''),
            'clave': tipo,
            'codigo_excel': valor_excel,
            'factura_en_zip': en_zip,
            'trama': trama,
        }
        avisos.append(aviso)
        row['_estado'] = f"AVISO: {TIPOS[tipo]}"
        row['_accion'] = (
            f"NO se modifico (decision de la clinica). Factura {numdoc}, codigo observado {valor}"
            f"{' - ' + detalle if detalle else ''}. Los demas errores de esta factura si se corrigieron."
        )
        row['_aviso_codigo'] = True

    # Errores de "Gasto por..." (2101-2109) de una factura con PROCEDIMIENTO
    # observado: el validador no puede clasificar un servicio cuyo codigo no
    # esta en el nomenclador, asi que no lo suma en su grupo contable y
    # reporta el campo como descuadrado (p.ej. lote 1000852, F005-5280:
    # Laboratorio 285.29 incluye Electrolitos 55.65 con codigo 330112). No
    # es un error aparte: se resuelve al corregir el codigo. No se toca.
    facturas_proc = {a['factura'] for a in avisos if a['tipo'] == TIPOS['procedimiento']}
    for row in error_rows:
        if row.get('_aviso_codigo'):
            continue
        coerror = str(row.get('coerror') or '').replace('.0', '').strip()
        numdoc = extract_numdoc(row.get('campo_clave', '')) or ''
        if numdoc in facturas_proc and coerror.startswith('210') and len(coerror) == 4:
            row['_estado'] = 'AVISO: consecuencia del codigo de procedimiento observado'
            row['_accion'] = (f"No se modifico: la factura {numdoc} tiene un procedimiento con codigo no "
                              f"registrado en el nomenclador; el validador no lo cuenta en su grupo contable "
                              f"y por eso marca este campo. Se resuelve al corregir ese codigo.")
            row['_aviso_codigo'] = True
    return avisos


def agrupar_avisos(avisos):
    """Un aviso por (factura, tipo, codigo): el mismo CIE10 observado en
    Tabla 2 y en Tabla 7 es UN solo problema."""
    vistos, out = {}, []
    for a in avisos:
        clave = (a['factura'], a['tipo'], a['codigo_observado'])
        if clave in vistos:
            prev = vistos[clave]
            prev['coerror'] = ', '.join(sorted(set(prev['coerror'].split(', ')) | {a['coerror']}))
            if a['dato_en_trama'] and not prev['dato_en_trama']:
                prev['dato_en_trama'] = a['dato_en_trama']
            if a.get('trama') and not prev.get('trama'):
                prev['trama'] = a['trama']
            continue
        vistos[clave] = dict(a)
        out.append(vistos[clave])
    return out


def texto_avisos(avisos):
    """Bloque de texto para la consola / ventana."""
    if not avisos:
        return ''
    grupos = {}
    for a in avisos:
        clave = (a['factura'], a['tipo'], a['codigo_observado'])
        if clave not in grupos or (a['dato_en_trama'] and not grupos[clave]):
            grupos[clave] = a['dato_en_trama']
    lineas = [f"*** AVISO: {len(grupos)} error(es) de CODIGO que NO se corrigen (revisar con la clinica/TEDEF): ***"]
    for (factura, tipo, codigo), dato in grupos.items():
        lineas.append(f"   - Factura {factura}: {tipo} -> {codigo}{'  [' + dato + ']' if dato else ''}")
    return '\n'.join(lineas) + '\n'
