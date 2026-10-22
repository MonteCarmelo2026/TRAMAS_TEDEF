# -*- coding: utf-8 -*-
"""
loaders.py
Carga del ZIP con las tramas del lote, del Excel de errores (SUSALUD/IAFAS)
y del catalogo GTIN (DS 024-2005-SA).
"""
import io
import zipfile

import openpyxl

from . import specs as S
from .fixedwidth import read_lines, detect_table, pad_line


class LoteTramas:
    """Representa el contenido de un lote TEDEF: cada tabla reconocida queda
    disponible como una lista de lineas de texto, indexada por su codigo
    (DFAC/DATE/DSER/DFAR/DDIA). Los archivos no reconocidos (Tabla 5, 6, 8,
    u otros) se guardan aparte para copiarlos sin cambios al ZIP de salida.
    """

    def __init__(self):
        self.tablas = {}          # codigo -> {'filename':..., 'lines':[...]}
        self.sin_reconocer = {}   # filename -> bytes originales (se copian tal cual)
        self.archivos_por_tabla = {}  # codigo -> lista de nombres de archivo originales (diagnostico)

    @classmethod
    def from_zip_bytes(cls, data: bytes):
        lote = cls()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                # si el usuario vuelve a subir un ZIP de salida de una
                # ejecucion anterior, no arrastramos nuestro propio reporte
                if info.filename.strip().lower() == 'reporte_correcciones.xlsx':
                    continue

                raw = zf.read(info.filename)

                if not raw.strip():
                    # archivo vacio (tablas sin datos, p.ej. Tabla 5/6/8
                    # cuando la prestacion no tuvo odontologia/actividades
                    # preventivas): se preserva tal cual, no se descarta.
                    lote.sin_reconocer[info.filename] = raw
                    continue

                lines = read_lines(raw)
                lines = [l for l in lines if l.strip() != '']
                if not lines:
                    lote.sin_reconocer[info.filename] = raw
                    continue

                first_line = lines[0]
                codigo = detect_table(info.filename, first_line)

                if codigo:
                    largo = S.TABLE_SPECS[codigo]['length']
                    lines = [pad_line(l, largo) for l in lines]
                    lote.archivos_por_tabla.setdefault(codigo, []).append(info.filename)
                    if codigo not in lote.tablas:
                        lote.tablas[codigo] = {'filename': info.filename, 'lines': lines}
                    else:
                        # ya existia un archivo para esa tabla (poco usual);
                        # se anexan las lineas
                        lote.tablas[codigo]['lines'].extend(lines)
                else:
                    lote.sin_reconocer[info.filename] = raw
        return lote

    def get_lines(self, codigo):
        entry = self.tablas.get(codigo)
        return entry['lines'] if entry else []

    def filename_for(self, codigo, default):
        entry = self.tablas.get(codigo)
        return entry['filename'] if entry else default

    def to_zip_bytes(self, extra_files=None):
        """extra_files: dict nombre->bytes con reportes adicionales a incluir."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for codigo, entry in self.tablas.items():
                from .fixedwidth import write_lines
                zf.writestr(entry['filename'], write_lines(entry['lines']))
            for filename, raw in self.sin_reconocer.items():
                zf.writestr(filename, raw)
            if extra_files:
                for filename, raw in extra_files.items():
                    zf.writestr(filename, raw)
        return buf.getvalue()


def _norm_header(h):
    return (str(h) if h is not None else '').strip().lower()


HEADER_MAP = {
    'nro': ['nro', 'n°', 'item', 'numero'],
    'ipress': ['ipress'],
    'lote': ['lote'],
    'tabla': ['tabla'],
    'nro_linea': ['nro linea', 'nro línea', 'linea', 'línea'],
    'campo_clave': ['campo clave'],
    'campo': ['campo'],
    'valor_observado': ['valor observado', 'valor'],
    'coerror': ['coerror', 'co error', 'codigo error', 'código error', 'cod error'],
    'descripcion': ['descripcion', 'descripción'],
}


def load_error_report(path_or_bytes):
    """Lee el Excel de errores de SUSALUD/IAFAS. Empareja columnas de forma
    flexible (case-insensitive, por coincidencia parcial) para tolerar
    pequeñas variaciones en los encabezados entre distintas IAFAS.

    Muchos reportes traen filas de titulo/metadata (nombre de la IPRESS,
    responsable, perfil, etc.) ANTES de la fila real de encabezados de
    columna, asi que se buscan los encabezados en las primeras ~30 filas
    en vez de asumir que es la primera.

    Devuelve una lista de diccionarios con llaves normalizadas:
    nro, ipress, lote, tabla, nro_linea, campo_clave, campo, valor_observado,
    coerror, descripcion.
    """
    wb = openpyxl.load_workbook(path_or_bytes, data_only=True)
    ws = wb.active

    todas_filas = list(ws.iter_rows(values_only=True))

    mejor_fila_idx = None
    mejor_matches = 0
    for i, row in enumerate(todas_filas[:30]):
        header_norm = [_norm_header(h) for h in row]
        matches = 0
        for key, aliases in HEADER_MAP.items():
            if any(h in aliases for h in header_norm) or any(
                any(alias in h for h in header_norm) for alias in aliases
            ):
                matches += 1
        if matches > mejor_matches:
            mejor_matches = matches
            mejor_fila_idx = i

    if mejor_fila_idx is None or mejor_matches < 3:
        raise ValueError(
            "No se pudo encontrar la fila de encabezados (Nro/Tabla/Campo Clave/...) "
            "en el Excel de errores dentro de las primeras 30 filas. "
            "Revisa que el archivo sea el reporte de errores de SUSALUD/IAFAS."
        )

    header = todas_filas[mejor_fila_idx]
    header_norm = [_norm_header(h) for h in header]

    col_index = {}
    columnas_usadas = set()

    # 1a pasada: coincidencia EXACTA (evita que "campo" matchee "campo clave")
    for key, aliases in HEADER_MAP.items():
        for i, h in enumerate(header_norm):
            if i in columnas_usadas:
                continue
            if h in aliases:
                col_index[key] = i
                columnas_usadas.add(i)
                break

    # 2a pasada: coincidencia parcial para las columnas que no matchearon exacto,
    # ordenando los alias mas largos primero para minimizar falsos positivos
    for key, aliases in HEADER_MAP.items():
        if key in col_index:
            continue
        for alias in sorted(aliases, key=len, reverse=True):
            encontrado = False
            for i, h in enumerate(header_norm):
                if i in columnas_usadas:
                    continue
                if alias in h:
                    col_index[key] = i
                    columnas_usadas.add(i)
                    encontrado = True
                    break
            if encontrado:
                break

    records = []
    for row in todas_filas[mejor_fila_idx + 1:]:
        if row is None or all(v is None for v in row):
            continue
        rec = {}
        for key, idx in col_index.items():
            val = row[idx] if idx < len(row) else None
            rec[key] = '' if val is None else str(val).strip()
        # descartar filas de pie de pagina / metadata (p.ej. "Generado: ...")
        # que no traen ni tabla, ni campo clave, ni codigo de error
        if not rec.get('tabla') and not rec.get('campo_clave') and not rec.get('coerror'):
            continue
        records.append(rec)
    return records


def load_catalog(path_or_bytes):
    """Carga el catalogo GTIN (DS 024-2005-SA) a una lista de diccionarios
    y un indice codigo->fila para busqueda O(1).
    """
    wb = openpyxl.load_workbook(path_or_bytes, data_only=True)
    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter)
    header_norm = [str(h).strip() for h in header]

    catalogo = []
    by_code = {}
    for row in rows_iter:
        if row is None or all(v is None for v in row):
            continue
        rec = {header_norm[i]: row[i] for i in range(min(len(header_norm), len(row)))}
        codigo = str(rec.get('CO_CODIGO', '') or '').strip()
        rec['_codigo'] = codigo
        catalogo.append(rec)
        if codigo:
            by_code[codigo] = rec
    return catalogo, by_code


def _cargar_filas_dict(path_or_bytes):
    """Helper generico: carga cualquier catalogo tabular a una lista de
    diccionarios usando la primera fila como encabezado."""
    wb = openpyxl.load_workbook(path_or_bytes, data_only=True)
    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter)
    header_norm = [str(h).strip() for h in header]

    filas = []
    for row in rows_iter:
        if row is None or all(v is None for v in row):
            continue
        rec = {header_norm[i]: row[i] for i in range(min(len(header_norm), len(row)))}
        filas.append(rec)
    return filas


def load_cie10_catalog(path_or_bytes):
    """Carga el catalogo CIE10 (columnas: NRO, CO_CODIGO, CO_CODIGO_MINSA,
    DE_DESCRIPCION, DE_SEXO, DE_EDAD, DE_ESTADO). Devuelve la lista de
    filas y un indice CODIGO(normalizado, mayusculas, sin espacios)->fila.
    """
    filas = _cargar_filas_dict(path_or_bytes)
    by_code = {}
    for rec in filas:
        codigo = str(rec.get('CO_CODIGO', '') or '').strip().upper()
        if codigo:
            by_code[codigo] = rec
    return filas, by_code


def load_nomenclador_catalog(path_or_bytes):
    """Carga el Nomenclador de Procedimientos y Servicios de la IPRESS
    (columnas: NRO, CO_RUC, CO_CODIGO, DE_PROCEDIMIENTO, CO_GRUPO_CONTABLE,
    DE_GRUPO_CONTABLE, DE_DETALLE_VALIDACION, DE_UNIDAD, CO_ESTANDAR,
    DE_ESTADO). Devuelve simplemente la lista de filas (la busqueda se
    hace por RUC + descripcion, no por codigo unico, ya que el mismo
    codigo puede repetirse entre distintas IPRESS).
    """
    return _cargar_filas_dict(path_or_bytes)
