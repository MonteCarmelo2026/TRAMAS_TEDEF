# -*- coding: utf-8 -*-
"""
catalogos.py

Catalogos para VERIFICAR codigos, en formato compacto (JSON):

  - gtin.json        : catalogo GTIN/EAN DS 024-2005-SA (codigo -> [tipo, descripcion, activo])
  - cie10.json       : catalogo CIE10 (codigo -> [descripcion, activo])
  - nomenclador.json : nomenclador de procedimientos de la IPRESS
                       (ruc -> codigo -> [descripcion, grupo contable, activo])

Estos catalogos CAMBIAN con el tiempo (DIGEMID agrega productos, la OMS
recodifica diagnosticos, la IPRESS actualiza su nomenclador), asi que:

  * se pueden actualizar en cualquier momento subiendo el Excel oficial
    (en la web: seccion "Catalogos"; por consola: construir_*());
  * se guardan en una carpeta propia (variable TEDEF_CATALOGOS_DIR) que
    sobrevive a los reinicios y a las actualizaciones del sistema; si ahi no
    hay un catalogo, se usa el que viene con el sistema (tedef_lib/data);
  * cada catalogo guarda el nombre del archivo y la fecha en que se cargo,
    para avisar cuando ya esta viejo.
"""
import json
import os
import re
from datetime import date

INCLUIDOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
ARCHIVOS = {'gtin': 'gtin.json', 'cie10': 'cie10.json', 'nomenclador': 'nomenclador.json'}
NOMBRES = {'gtin': 'Catalogo GTIN (DS 024-2005-SA)', 'cie10': 'Catalogo CIE10',
           'nomenclador': 'Nomenclador de procedimientos de la IPRESS'}
_CACHE = {}


def dir_usuario():
    return os.environ.get('TEDEF_CATALOGOS_DIR') or ''


def _ruta(tipo):
    """Primero la carpeta del usuario (catalogos actualizados), si no, los
    que vienen incluidos con el sistema."""
    nombre = ARCHIVOS[tipo]
    d = dir_usuario()
    if d and os.path.exists(os.path.join(d, nombre)):
        return os.path.join(d, nombre), 'actualizado'
    p = os.path.join(INCLUIDOS, nombre)
    return (p, 'incluido') if os.path.exists(p) else (None, None)


def _cargar(tipo):
    if tipo not in _CACHE:
        ruta, origen = _ruta(tipo)
        dato = None
        if ruta:
            try:
                with open(ruta, encoding='utf-8') as f:
                    dato = json.load(f)
                dato.setdefault('_meta', {})['fuente'] = origen
            except (OSError, ValueError):
                dato = None
        _CACHE[tipo] = dato
    return _CACHE[tipo]


def recargar():
    _CACHE.clear()


def disponible(tipo=None):
    if tipo:
        return _cargar(tipo) is not None
    return _cargar('gtin') is not None and _cargar('cie10') is not None


def info_catalogos():
    out = {}
    hoy = date.today()
    for tipo in ARCHIVOS:
        d = _cargar(tipo)
        if d is None:
            out[tipo] = {'nombre': NOMBRES[tipo], 'cargado': False}
            continue
        m = dict(d.get('_meta', {}))
        try:
            m['dias'] = (hoy - date.fromisoformat(m.get('generado', ''))).days
        except ValueError:
            m['dias'] = None
        m.update(nombre=NOMBRES[tipo], cargado=True)
        out[tipo] = m
    return out


# ---------------------------------------------------------------- consultas
def gtin(codigo):
    """None si no hay catalogo; {} si el codigo no existe;
    {'tipo','descripcion','activo'} si existe."""
    cat = _cargar('gtin')
    if cat is None:
        return None
    v = cat['codigos'].get(str(codigo or '').strip())
    if not v:
        return {}
    return {'tipo': v[0], 'descripcion': v[1], 'activo': v[2] == 1}


def cie10(codigo):
    cat = _cargar('cie10')
    if cat is None:
        return None
    c = str(codigo or '').strip().upper()
    v = cat['codigos'].get(c)
    if v is None and len(c) == 4 and '.' not in c:
        v = cat['codigos'].get(c[:3] + '.' + c[3:])
    if not v:
        return {}
    return {'descripcion': v[0], 'activo': v[1] == 1}


def _norm_proc(c):
    return str(c or '').strip().upper()


def nomenclador(codigo, ruc=''):
    """None si no hay nomenclador (o no tiene datos de ese RUC); {} si el
    codigo no existe; {'descripcion','grupo','activo'} si existe."""
    cat = _cargar('nomenclador')
    if cat is None:
        return None
    por_ruc = cat['codigos']
    tabla = por_ruc.get(str(ruc or '').strip()) or (por_ruc.get('*') if '*' in por_ruc else None)
    if tabla is None:
        if len(por_ruc) == 1:
            tabla = next(iter(por_ruc.values()))
        else:
            return None
    c = _norm_proc(codigo)
    v = tabla.get(c) or tabla.get(c.lstrip('0'))
    if not v:
        return {}
    return {'descripcion': v[0], 'grupo': v[1], 'activo': v[2] == 1}


# ------------------------------------------------------------- construccion
def _filas(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            cab = None
            for n, row in enumerate(it):
                vals = [re.sub(r'\s+', '_', str(x or '').strip().upper()) for x in row]
                if 'CO_CODIGO' in vals:
                    cab = vals
                    break
                if n > 40:
                    break
            if cab is None:
                continue
            for row in it:
                yield {cab[i]: row[i] for i in range(min(len(cab), len(row)))}
            return
        raise ValueError('No encontre la columna CO_CODIGO en el Excel. Revisa que sea el catalogo oficial.')
    finally:
        wb.close()


def _activo(v):
    v = str(v or '').strip().lower()
    return 0 if v in ('inactivo', 'baja', 'anulado', 'no', '0', 'i') else 1


def _guardar(tipo, codigos, origen, extra=None):
    d = dir_usuario() or INCLUIDOS
    os.makedirs(d, exist_ok=True)
    n = sum(len(v) for v in codigos.values()) if tipo == 'nomenclador' else len(codigos)
    if n == 0:
        raise ValueError('El Excel no tiene ningun codigo. Revisa que sea el archivo correcto.')
    meta = {'origen': os.path.basename(origen), 'generado': date.today().isoformat(), 'codigos': n}
    meta.update(extra or {})
    with open(os.path.join(d, ARCHIVOS[tipo]), 'w', encoding='utf-8') as f:
        json.dump({'_meta': meta, 'codigos': codigos}, f, ensure_ascii=False, separators=(',', ':'))
    recargar()
    return meta


def construir_gtin(path, nombre_origen=None):
    g = {}
    for r in _filas(path):
        cod = str(r.get('CO_CODIGO') or '').strip()
        if not cod:
            continue
        desc = ' '.join(str(r.get(k) or '').strip() for k in
                        ('DE_NOMBRE', 'DE_CONCENTRACION', 'DE_FORMA_FARMACEUTICA', 'DE_PRESENTACION'))
        g[cod] = [str(r.get('DE_TIPO_FARMACIA') or '').strip(), ' '.join(desc.split()), _activo(r.get('DE_ESTADO'))]
    return _guardar('gtin', g, nombre_origen or path)


def construir_cie10(path, nombre_origen=None):
    c = {}
    for r in _filas(path):
        cod = str(r.get('CO_CODIGO') or '').strip().upper()
        if not cod:
            continue
        c[cod] = [' '.join(str(r.get('DE_DESCRIPCION') or '').split()), _activo(r.get('DE_ESTADO'))]
    return _guardar('cie10', c, nombre_origen or path)


def construir_nomenclador(path, nombre_origen=None):
    por_ruc = {}
    for r in _filas(path):
        cod = _norm_proc(r.get('CO_CODIGO'))
        if not cod:
            continue
        ruc = str(r.get('CO_RUC') or '*').strip() or '*'
        desc = ' '.join(str(r.get('DE_PROCEDIMIENTO') or r.get('DE_DESCRIPCION') or '').split())
        grupo = ' '.join(str(r.get('DE_GRUPO_CONTABLE') or '').split())
        por_ruc.setdefault(ruc, {})[cod] = [desc, grupo, _activo(r.get('DE_ESTADO'))]
    return _guardar('nomenclador', por_ruc, nombre_origen or path, {'rucs': sorted(por_ruc)})


def construir(tipo, path, nombre_origen=None):
    return {'gtin': construir_gtin, 'cie10': construir_cie10,
            'nomenclador': construir_nomenclador}[tipo](path, nombre_origen)
