# -*- coding: utf-8 -*-
"""
web_api.py

Puente entre la aplicacion web (Node + Pyodide) y el corrector TEDEF
(tedef_lib). Recibe las rutas del ZIP del lote y del Excel de errores ya
escritas en el sistema de archivos de Pyodide, ejecuta la correccion con
exactamente la misma logica que la version de escritorio
(tedef_lib.core.run) y devuelve:

  - un resumen en JSON listo para mostrar en pantalla
  - los archivos de salida escritos en `out_dir`:
      * el ZIP para TEDEF (SOLO las tramas .txt, con los mismos nombres y en
        el mismo orden que el ZIP original -sin el reporte adentro-)
      * cada trama .txt por separado
      * REPORTE_correcciones.xlsx
"""
import io
import json
import os
import re
import zipfile
from datetime import datetime

from tedef_lib import specs as S
from tedef_lib.core import run
from tedef_lib.fixedwidth import get_field, extract_numdoc, write_lines

TABLAS = {
    'dfac': 'Tabla 1 - Factura',
    'date': 'Tabla 2 - Atencion',
    'dser': 'Tabla 3 - Servicios',
    'dfar': 'Tabla 4 - Farmacia',
    'dden': 'Tabla 5 - Odontologia',
    'dpre': 'Tabla 6 - Actividades preventivas',
    'ddia': 'Tabla 7 - Diagnosticos',
    'dprv': 'Tabla 8 - Proveedores',
}


def _cabecera_excel(excel_path):
    """IPRESS y fecha de generacion que trae el Excel de la IAFAS en sus
    primeras filas (no son parte de las filas de error)."""
    info = {}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        for row in ws.iter_rows(min_row=1, max_row=60, values_only=True):
            for celda in row:
                txt = str(celda or '').strip()
                if txt.upper().startswith('IPRESS:'):
                    info['ipress'] = txt.split(':', 1)[1].strip()
                elif txt.lower().startswith('generado:'):
                    info['generado'] = txt.split(':', 1)[1].strip()
        wb.close()
    except Exception:
        pass
    return info


def _datos_nombre_zip(nombre):
    """937_RUC_IPRESS_IAFAS_LOTE_PERIODO_FECHA[_N].zip"""
    base = os.path.splitext(os.path.basename(nombre or ''))[0]
    p = base.split('_')
    if len(p) >= 7 and p[0].isdigit():
        d = {'ruc': p[1], 'ipress_codigo': p[2], 'iafas': p[3], 'lote': p[4], 'periodo': p[5], 'fecha': p[6]}
        if len(p) >= 8 and p[7].isdigit():
            d['envio'] = p[7]
        return d
    return {}


def _categoria(row):
    estado = str(row.get('_estado') or '')
    accion = str(row.get('_accion') or '').lower()
    if estado.startswith('AVISO') or estado.startswith('Factura NO incluida'):
        return 'aviso'
    if estado.startswith('Factura RETIRADA') or estado.startswith('Factura fuera del lote'):
        return 'retirada'
    if estado == 'No reconocido':
        return 'no_reconocido'
    if row.get('_aplicado') or any(k in accion for k in (
            'se ajusto', 'se movio', 'se corrigio', 'se corrigieron', 'se reemplazo', 'se recalcularon', 'se reordenaron')):
        return 'corregido'
    if 'no se requirio' in accion or 'ya cuadraba' in accion or 'ya coincidia' in accion \
            or 'dentro de' in accion:
        return 'sin_cambio'
    return 'revisar'


def _txt(v):
    return '' if v is None else str(v)


def procesar(zip_path, excel_path, out_dir, modo='avisar', zip_nombre='', previo_json=None, retirar_json=None, cantidad_uno=False):
    """previo_json: resumen (JSON) del envio anterior del MISMO lote cuando se
    vuelve a subir el lote ya arreglado. Activa el modo reenvio y agrega al
    resumen el bloque 'reenvio' con el veredicto."""
    previo = json.loads(previo_json) if previo_json else None
    retirar = json.loads(retirar_json) if retirar_json else None
    reenvio = previo is not None
    os.makedirs(out_dir, exist_ok=True)
    with open(zip_path, 'rb') as f:
        zip_bytes = f.read()

    result = run(zip_bytes=zip_bytes, errores_path_or_bytes=excel_path, modo_codigos=modo, reenvio=reenvio,
                 previos=(previo or {}).get('avisos') if reenvio else None, retirar_facturas=retirar, cantidad_uno=bool(cantidad_uno))
    lote = result['lote']

    # ---- archivos de salida: mismo orden y nombres que el ZIP original
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zin:
        originales = [(i.filename, zin.read(i.filename)) for i in zin.infolist() if not i.is_dir()
                      and i.filename.strip().lower() != 'reporte_correcciones.xlsx']
    corregidos = {}
    for codigo, entry in lote.tablas.items():
        corregidos[entry['filename']] = write_lines(entry['lines'])
    for nombre, raw in lote.sin_reconocer.items():
        corregidos[nombre] = raw

    archivos_txt = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zout:
        for nombre, raw_orig in originales:
            nuevo = corregidos.get(nombre, raw_orig)
            zout.writestr(nombre, nuevo)
            base = os.path.basename(nombre)
            with open(os.path.join(out_dir, base), 'wb') as f:
                f.write(nuevo)
            lin_o = raw_orig.replace(b'\r\n', b'\n').split(b'\n') if raw_orig else []
            lin_n = nuevo.replace(b'\r\n', b'\n').split(b'\n') if nuevo else []
            cambiadas = sum(1 for a, b in zip(lin_o, lin_n) if a != b) + abs(len(lin_o) - len(lin_n))
            pref = base[:4].lower()
            archivos_txt.append({
                'nombre': base,
                'tabla': TABLAS.get(pref, ''),
                'bytes': len(nuevo),
                'lineas': (nuevo.count(b'\n') + (1 if nuevo and not nuevo.endswith(b'\n') else 0)) if nuevo else 0,
                'lineas_cambiadas': cambiadas,
            })
    nombre_zip = os.path.basename(zip_nombre) if zip_nombre else 'lote_corregido.zip'
    if not nombre_zip.lower().endswith('.zip'):
        nombre_zip += '.zip'
    with open(os.path.join(out_dir, nombre_zip), 'wb') as f:
        f.write(buf.getvalue())
    nombre_reporte = 'REPORTE_correcciones.xlsx'
    with open(os.path.join(out_dir, nombre_reporte), 'wb') as f:
        f.write(result['reporte_bytes'])

    # ---- datos del lote
    meta = _datos_nombre_zip(zip_nombre)
    meta.update(_cabecera_excel(excel_path))
    dfac = lote.get_lines('DFAC')
    if dfac:
        meta.setdefault('lote', get_field(dfac[0], S.DFAC, 'NumeroLote').strip())
        meta.setdefault('iafas', get_field(dfac[0], S.DFAC, 'CodigoIAFAS').strip())
    if result.get('lote_numero'):
        meta['lote'] = result['lote_numero']
    meta['facturas'] = len({get_field(l, S.DFAC, 'NumDocPago').strip() for l in dfac})
    meta['procesado'] = datetime.now().strftime('%d/%m/%Y %H:%M')

    errores = []
    for row in result['errores_reconocidos']:
        errores.append({
            'nro': _txt(row.get('nro')).replace('.0', ''),
            'factura': extract_numdoc(row.get('campo_clave', '')) or '',
            'tabla': _txt(row.get('tabla')),
            'linea': _txt(row.get('nro_linea')),
            'campo': _txt(row.get('campo')),
            'valor': _txt(row.get('valor_observado')),
            'coerror': _txt(row.get('coerror')).replace('.0', ''),
            'descripcion': _txt(row.get('descripcion')),
            'estado': _txt(row.get('_estado')),
            'accion': _txt(row.get('_accion')),
            'categoria': _categoria(row),
        })

    cambios = []
    for c in result['cambios']:
        if not c.get('ok'):
            continue
        cambios.append({
            'factura': _txt(c.get('numdoc')).strip(),
            'donde': _txt(c.get('tabla_ajustada')),
            'producto': _txt(c.get('producto')),
            'antes': _txt(c.get('monto_antes') or c.get('codigo_antes')),
            'despues': _txt(c.get('monto_despues') or c.get('codigo_despues')),
            'delta': _txt(c.get('delta')),
            'detalle': _txt(c.get('motivo')),
        })

    pendientes = [{
        'factura': _txt(p.get('numdoc')),
        'tipo': _txt(p.get('codigo_invalido')),
        'detalle': _txt(p.get('candidatos')),
    } for p in result['pendientes']]

    # ---- ajustar el resultado de cada fila al ESTADO FINAL del lote
    facturas_zip = {get_field(l, S.DFAC, 'NumDocPago').strip() for l in dfac}
    facturas_problema = {str(p['factura']).strip() for p in pendientes}
    for v in result['verificacion']:
        facturas_problema.add(v.split(':')[0].strip())
    cu_facturas = {c['factura'] for c in cambios if 'cantidad 1 x monto' in c['donde'] or 'ajuste de precio unitario a monto' in c['donde']}
    primera = {}
    for e, row in zip(errores, result['errores_reconocidos']):
        clave = row.get('campo_clave')
        if 'misma linea ya procesada' in e['accion'].lower() and clave in primera:
            e['categoria'], e['accion'] = primera[clave]['categoria'], primera[clave]['accion']
        if e['factura'] and e['factura'] not in facturas_zip and e['categoria'] != 'retirada':
            if reenvio:
                e['categoria'] = 'retirada'
                e['accion'] = (f"La factura {e['factura']} ya no viene en el lote (se saco para enviarla aparte); "
                               f"este error no aplica a este envio.")
            else:
                e['categoria'] = 'aviso'
                e['accion'] = f"La factura {e['factura']} no viene en este ZIP; no hay nada que corregir aqui."
        elif (e['factura'] in cu_facturas and e['factura'] not in facturas_problema
              and e['coerror'] in ('4030', '3030', '4105', '3105')):
            e['categoria'] = 'corregido'
            e['accion'] = ("Se ajusto el precio unitario (o la cantidad, si activaste la opcion) en esta factura (ver Cambios): "
                           "la multiplicacion queda dentro de la tolerancia.")
        elif e['factura'] in facturas_problema and e['categoria'] in ('corregido', 'sin_cambio', 'revisar'):
            e['categoria'] = 'revisar'
            e['accion'] = ('La factura quedo con un problema sin resolver al final (ver Pendientes). ' + e['accion'])
        primera.setdefault(clave, e)

    conteo = {}
    for e in errores:
        conteo[e['categoria']] = conteo.get(e['categoria'], 0) + 1

    if result['verificacion'] or pendientes:
        estado = 'revisar'
    elif result['avisos']:
        estado = 'avisos'
    else:
        estado = 'listo'

    avisos_resueltos = result.get('avisos_resueltos', [])
    bloque_reenvio = _bloque_reenvio(previo, meta, result['avisos'], avisos_resueltos, pendientes,
                                     result['verificacion']) if reenvio else None

    resumen = {
        'estado': estado,
        'reenvio': bloque_reenvio,
        'avisos_resueltos': avisos_resueltos,
        'meta': meta,
        'modo': modo,
        'conteo': conteo,
        'total_errores': len(errores),
        'errores': errores,
        'cambios': cambios,
        'pendientes': pendientes,
        'avisos': result['avisos'],
        'verificacion': result['verificacion'],
        'facturas_retiradas': result.get('facturas_retiradas', []),
        'retiradas_detalle': [{'factura': r['factura'], 'motivo': r['motivo'], 'codigo': r['codigo_observado']}
                              for r in result.get('retiradas', [])],
        'pasadas': result.get('pasadas'),
        'archivos': {
            'zip': {'nombre': nombre_zip, 'bytes': len(buf.getvalue())},
            'reporte': {'nombre': nombre_reporte, 'bytes': len(result['reporte_bytes'])},
            'tramas': archivos_txt,
        },
        'resumen_texto': result['resumen'],
    }
    return json.dumps(resumen, ensure_ascii=False)


def _bloque_reenvio(previo, meta, avisos, resueltos, pendientes, verificacion):
    """Compara el envio anterior del lote con el que se acaba de subir y da
    un veredicto: 'pasa' (lo observado quedo resuelto y el lote cuadra) o
    'no_pasa'."""
    pm = previo.get('meta') or {}
    mismo_lote = not pm.get('lote') or not meta.get('lote') or str(pm.get('lote')) == str(meta.get('lote'))
    items = []
    for a in previo.get('avisos') or []:
        fac, clave = a.get('factura'), a.get('clave')
        r = next((x for x in resueltos if x.get('factura') == fac and x.get('clave') == clave), None)
        sigue = next((x for x in avisos if x.get('factura') == fac and x.get('clave') == clave
                      and x.get('origen') != 'catalogo'), None)
        if r:
            estado, detalle = r.get('estado_reenvio'), r.get('detalle_reenvio')
        elif sigue:
            estado = 'sigue'
            detalle = (sigue.get('dato_en_trama') if sigue.get('estado_reenvio') == 'cambiado_invalido'
                       else f"La factura sigue con el codigo {sigue.get('codigo_observado')}.")
            if sigue.get('estado_reenvio') == 'cambiado_invalido':
                estado = 'cambiado_invalido'
        else:
            estado, detalle = 'resuelto', 'Ya no aparece como problema en este envio.'
        items.append({'factura': fac, 'tipo': a.get('tipo'), 'clave': clave,
                      'codigo_antes': a.get('codigo_observado'), 'estado': estado, 'detalle': detalle})
    previos = {(i['factura'], i['clave']) for i in items}
    nuevos = [a for a in avisos if (a.get('factura'), a.get('clave')) not in previos]

    fac_pend_antes = {p.get('factura') for p in previo.get('pendientes') or []}
    fac_pend_ahora = {p['factura'] for p in pendientes} | {v.split(':')[0].strip() for v in verificacion}
    pendientes_resueltos = sorted(fac_pend_antes - fac_pend_ahora)

    problemas = (not mismo_lote) or bool(avisos) or bool(pendientes) or bool(verificacion) \
        or any(i['estado'] in ('sigue', 'cambiado_invalido') for i in items)
    veredicto = 'no_pasa' if problemas else 'pasa'
    return {
        'veredicto': veredicto,
        'lote_anterior': pm.get('lote'),
        'envio_anterior': pm.get('envio'),
        'mismo_lote': mismo_lote,
        'items': items,
        'nuevos_avisos': nuevos,
        'pendientes_resueltos': pendientes_resueltos,
        'pendientes_ahora': sorted(fac_pend_ahora),
    }

