# -*- coding: utf-8 -*-
"""
verificacion_codigos.py

Dos verificaciones de CODIGOS que usan los catalogos compactos (catalogos.py):

1) resolver_avisos(): cuando el Excel de la IAFAS trae un error de codigo
   (medicamento 4028, procedimiento 3029, CIE10 2065/7012) pero el ZIP que se
   sube YA TRAE ESE CODIGO CAMBIADO (la clinica lo arreglo y se esta
   volviendo a subir el lote), el aviso no tiene sentido: se revisa la linea
   de la trama y se marca como RESUELTO si
     - medicamento: el codigo de esa linea cambio y el nuevo esta ACTIVO en
       el catalogo GTIN;
     - CIE10: el codigo observado ya no aparece en Tabla 2 ni Tabla 7 de la
       factura;
     - procedimiento: el codigo cambio (no hay nomenclador de la IPRESS para
       validar el nuevo: se marca resuelto "por confirmar");
     - en un reenvio, la factura ya no viene en el lote (se saco para
       mandarla aparte).
   Si el codigo cambio a OTRO que tampoco esta en el catalogo, sigue como
   aviso, con el codigo nuevo.

2) revisar_codigos_lote(): revisa TODO el lote, no solo lo que trae el Excel:
     - productos tipo M (Tabla 4) cuyo GTIN no existe o esta inactivo;
     - diagnosticos de Tabla 2 y Tabla 7 inactivos o inexistentes en CIE10.
   Lo que encuentre se avisa ANTES de enviar (la IAFAS lo rechazaria con
   4028 / 2065 / 7012 en la siguiente validacion).
"""
from . import specs as S
from . import catalogos
from .fixedwidth import get_field, extract_numdoc
from .matcher import lines_for_numdoc
from .avisos_codigos import TIPOS, LINEAS_PROTEGIDAS, CIE10_RE


def _linea(lote, tabla, numdoc, correlativo):
    spec = S.DFAR if tabla == 'DFAR' else S.DSER
    campo = 'CorrelativoProducto' if tabla == 'DFAR' else 'CorrelativoServicio'
    lines = lote.get_lines(tabla)
    for i in lines_for_numdoc(lines, spec, numdoc):
        if get_field(lines[i], spec, campo).strip() == str(correlativo).strip():
            return lines[i]
    return None


def _ruc_lote(lote):
    for tabla, spec in (('DSER', S.DSER), ('DFAC', S.DFAC)):
        lines = lote.get_lines(tabla)
        if lines:
            return get_field(lines[0], spec, 'RUC').strip()
    return ''


# Si mas de esta fraccion de los codigos de procedimiento del lote NO estan en
# el nomenclador cargado, se asume que el archivo no corresponde (otra IPRESS,
# otro formato de codigo...) y NO se usa: mejor no verificar que llenar el lote
# de falsas alarmas.
UMBRAL_NOMENCLADOR = 0.30
_ESTADO_NOMENCLADOR = {}


def _nomenclador_usable(lote):
    if id(lote) in _ESTADO_NOMENCLADOR:
        return _ESTADO_NOMENCLADOR[id(lote)]['usable']
    est = {'usable': False, 'faltan': 0, 'total': 0}
    if catalogos.disponible('nomenclador'):
        ruc = _ruc_lote(lote)
        codigos = {get_field(l, S.DSER, 'CodClasificacion').strip() for l in lote.get_lines('DSER')} - {''}
        if codigos and catalogos.nomenclador(next(iter(codigos)), ruc) is not None:
            faltan = [c for c in codigos if not catalogos.nomenclador(c, ruc)]
            est.update(total=len(codigos), faltan=len(faltan),
                       usable=len(faltan) <= UMBRAL_NOMENCLADOR * len(codigos))
        else:
            est['sin_ruc'] = True
    _ESTADO_NOMENCLADOR.clear()
    _ESTADO_NOMENCLADOR[id(lote)] = est
    return est['usable']


def estado_nomenclador(lote):
    _nomenclador_usable(lote)
    return dict(_ESTADO_NOMENCLADOR.get(id(lote), {}))


def estado_aviso(aviso, lote, reenvio=False, previos=None):
    """Devuelve (estado, detalle, codigo_ahora). estado: 'vigente',
    'resuelto', 'resuelto_por_confirmar', 'cambiado_invalido', 'fuera'."""
    clave = aviso.get('clave')
    obs = aviso.get('codigo_observado', '')
    t = aviso.get('trama') or {}
    if not aviso.get('factura_en_zip', True):
        if reenvio:
            return 'fuera', 'La factura ya no viene en el lote (se saco para enviarla aparte).', ''
        return 'vigente', '', ''
    if clave == 'medicamento':
        ahora = t.get('codigo_actual', '')
        if not ahora or ahora == obs:
            return 'vigente', '', ahora
        info = catalogos.gtin(ahora)
        if info is None:
            return 'resuelto_por_confirmar', f'El codigo cambio de {obs} a {ahora}. TEDEF validara el codigo nuevo.', ahora
        if info and info['activo']:
            return 'resuelto', f'El codigo cambio de {obs} a {ahora}: {info["descripcion"]} (activo en el catalogo GTIN).', ahora
        return 'cambiado_invalido', f'El codigo cambio de {obs} a {ahora}, pero {ahora} tampoco esta activo en el catalogo GTIN.', ahora
    if clave == 'procedimiento':
        ahora = t.get('codigo_actual', '')
        if not ahora or ahora == obs:
            return 'vigente', '', ahora
        info = catalogos.nomenclador(ahora, _ruc_lote(lote)) if _nomenclador_usable(lote) else None
        if info is None:
            return ('resuelto_por_confirmar',
                    f'El codigo cambio de {obs} a {ahora} ("{t.get("descripcion", "")}"). TEDEF validara que '
                    f'{ahora} este en el nomenclador de la IPRESS.', ahora)
        if info and info['activo']:
            return ('resuelto', f'El codigo cambio de {obs} a {ahora}: {info["descripcion"]} '
                                f'(activo en el nomenclador de la IPRESS).', ahora)
        return ('cambiado_invalido', f'El codigo cambio de {obs} a {ahora}, pero {ahora} tampoco esta activo en el '
                                     f'nomenclador de la IPRESS.', ahora)
    if clave == 'cie10':
        if t.get('presente'):
            # el codigo que hay HOY en esa posicion (puede ser el nuevo si el
            # Excel no traia el codigo y se ubico por correlativo, p.ej. 7012)
            info = catalogos.cie10(obs)
            # sin catalogo y con el Excel sin codigo (el validador puso el
            # numero de factura, coError 7012): se compara con el codigo que
            # tenia ESA factura en el envio anterior del mismo lote
            if info is None and previos and not CIE10_RE.match(aviso.get('codigo_excel') or ''):
                antes = {p.get('codigo_observado') for p in previos
                         if p.get('factura') == aviso.get('factura') and p.get('clave') == 'cie10'}
                if antes and obs not in antes:
                    return ('resuelto', f'El diagnostico en esa posicion ahora es {obs} (antes '
                                        f'{", ".join(sorted(antes))}).', obs)
            if info and info['activo']:
                anterior = aviso.get('codigo_excel') or ''
                if not CIE10_RE.match(anterior):
                    anterior = ''
                return ('resuelto', f'El diagnostico en esa posicion ahora es {obs}: {info["descripcion"]} '
                                    f'(activo en el catalogo CIE10){" (antes " + anterior + ")" if anterior and anterior != obs else ""}.', obs)
            return 'vigente', '', obs
        return 'resuelto', f'El diagnostico {obs} ya no aparece en la factura (Tabla 2 ni Tabla 7).', ''
    return 'vigente', '', ''


def resolver_avisos(avisos, lote, error_rows, reenvio=False, previos=None):
    """Separa los avisos que la trama YA corrige. Actualiza las filas del
    Excel correspondientes. Devuelve (vigentes, resueltos)."""
    vigentes, resueltos = [], []
    for a in avisos:
        estado, detalle, ahora = estado_aviso(a, lote, reenvio, previos)
        if estado == 'vigente':
            vigentes.append(a)
            continue
        if estado == 'cambiado_invalido':
            a = dict(a, codigo_anterior=a['codigo_observado'], codigo_observado=ahora,
                     dato_en_trama=detalle, estado_reenvio=estado)
            vigentes.append(a)
            continue
        r = dict(a, estado_reenvio=estado, detalle_reenvio=detalle, codigo_ahora=ahora)
        # el mismo diagnostico observado en Tabla 2 y en Tabla 7 es UN solo problema resuelto
        if any(x['factura'] == r['factura'] and x['clave'] == r['clave'] == 'cie10' for x in resueltos):
            continue
        resueltos.append(r)
        t = a.get('trama') or {}
        if t.get('tabla') in ('DFAR', 'DSER') and str(t.get('correlativo', '')).isdigit():
            LINEAS_PROTEGIDAS.discard((a['factura'], t['tabla'], int(t['correlativo'])))

    # actualizar las filas del Excel de los avisos resueltos
    resueltas = {(r['factura'], r['clave']): r for r in resueltos}
    facturas_proc_resueltas = {r['factura'] for r in resueltos if r['clave'] == 'procedimiento'}
    for row in error_rows:
        nd = extract_numdoc(row.get('campo_clave', '')) or ''
        if not row.get('_aviso_codigo'):
            continue
        estado = str(row.get('_estado') or '')
        if estado.startswith('AVISO: consecuencia') and nd in facturas_proc_resueltas:
            # el procedimiento ya se corrigio: este error vuelve a tratarse normal
            row['_aviso_codigo'] = False
            row['_estado'] = 'No reconocido'
            continue
        for (fac, clave), r in resueltas.items():
            if fac == nd and TIPOS[clave] in estado:
                row['_estado'] = ('Codigo YA corregido en la trama' if r['estado_reenvio'] != 'fuera'
                                  else 'Factura fuera del lote')
                row['_accion'] = r['detalle_reenvio']
                row['_aplicado'] = r['estado_reenvio'] in ('resuelto', 'resuelto_por_confirmar')
    return vigentes, resueltos


def revisar_codigos_lote(lote, avisos_existentes=()):
    """Codigos de TODO el lote que no estan activos en los catalogos y que
    no vinieron ya como aviso. Devuelve una lista de avisos 'preventivos'."""
    if not catalogos.disponible():
        return []
    ya = {(a.get('factura'), a.get('codigo_observado')) for a in avisos_existentes}
    nuevos = []

    lines = lote.get_lines('DFAR')
    for l in lines:
        if get_field(l, S.DFAR, 'TipoProducto').strip() != 'M':
            continue
        nd = get_field(l, S.DFAR, 'NumDocPago').strip()
        cod = get_field(l, S.DFAR, 'CodigoProducto').strip()
        if (nd, cod) in ya:
            continue
        info = catalogos.gtin(cod)
        if info and info['activo']:
            continue
        corr = get_field(l, S.DFAR, 'CorrelativoProducto').strip()
        ya.add((nd, cod))
        nuevos.append({
            'factura': nd, 'tipo': TIPOS['medicamento'], 'clave': 'medicamento', 'codigo_observado': cod,
            'coerror': '', 'origen': 'catalogo', 'factura_en_zip': True,
            'dato_en_trama': (f"Tabla 4, producto {corr}: el codigo {cod} "
                              f"{'esta INACTIVO' if info else 'no existe'} en el catalogo GTIN. "
                              f"Detectado por el sistema: la IAFAS lo rechazaria (coError 4028)."),
        })

    if _nomenclador_usable(lote):
        ruc = _ruc_lote(lote)
        for l in lote.get_lines('DSER'):
            nd = get_field(l, S.DSER, 'NumDocPago').strip()
            cod = get_field(l, S.DSER, 'CodClasificacion').strip()
            if not cod or (nd, cod) in ya:
                continue
            info = catalogos.nomenclador(cod, ruc)
            if info and info['activo']:
                continue
            ya.add((nd, cod))
            corr = get_field(l, S.DSER, 'CorrelativoServicio').strip()
            nuevos.append({
                'factura': nd, 'tipo': TIPOS['procedimiento'], 'clave': 'procedimiento', 'codigo_observado': cod,
                'coerror': '', 'origen': 'catalogo', 'factura_en_zip': True,
                'dato_en_trama': (f"Tabla 3, servicio {corr}: '{get_field(l, S.DSER, 'DescripcionServicio').strip()}' "
                                  f"con codigo {cod}, que {'esta INACTIVO' if info else 'no existe'} en el nomenclador "
                                  f"de la IPRESS. Detectado por el sistema: la IAFAS lo rechazaria (coError 3029)."),
            })

    for codigo_tabla, spec, campos, nombre in (('DATE', S.DATE, ('PrimerDiag', 'SegundoDiag', 'TercerDiag'), 'Tabla 2'),
                                               ('DDIA', S.DDIA, ('CodigoDiagnostico',), 'Tabla 7')):
        for l in lote.get_lines(codigo_tabla):
            nd = get_field(l, spec, 'NumDocPago').strip()
            for campo in campos:
                cod = get_field(l, spec, campo).strip()
                if not cod or (nd, cod) in ya:
                    continue
                info = catalogos.cie10(cod)
                if info and info['activo']:
                    continue
                ya.add((nd, cod))
                nuevos.append({
                    'factura': nd, 'tipo': TIPOS['cie10'], 'clave': 'cie10', 'codigo_observado': cod,
                    'coerror': '', 'origen': 'catalogo', 'factura_en_zip': True,
                    'dato_en_trama': (f"{nombre}: el diagnostico {cod} "
                                      f"{'esta INACTIVO' if info else 'no existe'} en el catalogo CIE10"
                                      f"{' (' + info['descripcion'] + ')' if info else ''}. Detectado por el "
                                      f"sistema: la IAFAS lo rechazaria (coError 2065/7012)."),
                })
    return nuevos


def advertencias_catalogos(avisos_excel, lote):
    """Avisos sobre los PROPIOS catalogos:
      - la IAFAS observo un codigo que el catalogo cargado da como valido ->
        el catalogo cargado esta desactualizado;
      - un catalogo tiene mas de 30 dias;
      - el nomenclador cargado no coincide con los codigos de las tramas."""
    out = []
    for a in avisos_excel:
        if a.get('origen') == 'catalogo':
            continue
        cod, clave = a.get('codigo_observado'), a.get('clave')
        if clave == 'medicamento':
            info, tipo = catalogos.gtin(cod), 'gtin'
        elif clave == 'cie10':
            info, tipo = catalogos.cie10(cod), 'cie10'
        elif clave == 'procedimiento' and _nomenclador_usable(lote):
            info, tipo = catalogos.nomenclador(cod, _ruc_lote(lote)), 'nomenclador'
        else:
            continue
        if info and info.get('activo'):
            out.append({'catalogo': tipo, 'nivel': 'desactualizado',
                        'texto': f"La IAFAS rechazo el codigo {cod} (factura {a.get('factura')}), pero el "
                                 f"{catalogos.NOMBRES[tipo]} cargado lo tiene como valido. El catalogo de la "
                                 f"IAFAS es mas nuevo: actualizalo para que la verificacion sea confiable."})
    for tipo, m in catalogos.info_catalogos().items():
        if m.get('cargado') and m.get('dias') is not None and m['dias'] > 30:
            out.append({'catalogo': tipo, 'nivel': 'viejo',
                        'texto': f"El {m['nombre']} se cargo hace {m['dias']} dias ({m.get('origen', '')}). "
                                 f"Si hay una version nueva, actualizalo."})
    est = estado_nomenclador(lote)
    if catalogos.disponible('nomenclador') and not est.get('usable') and (est.get('total') or est.get('sin_ruc')):
        out.append({'catalogo': 'nomenclador', 'nivel': 'no_coincide',
                    'texto': (f"El nomenclador cargado no se uso: {est.get('faltan')} de {est.get('total')} codigos de "
                              f"procedimiento de este lote no aparecen en el. Puede ser de otra IPRESS o tener otro "
                              f"formato de codigo." if est.get('total') else
                              "El nomenclador cargado no tiene datos del RUC de esta IPRESS; no se uso.")})
    return out
