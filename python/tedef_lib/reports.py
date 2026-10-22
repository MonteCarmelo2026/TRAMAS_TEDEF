# -*- coding: utf-8 -*-
"""
reports.py
Genera el reporte Excel (dos hojas: 'Cambios aplicados' y
'Pendientes de revision manual') que se incluye dentro del ZIP de salida.
"""
import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def _autosize(ws):
    for col_cells in ws.columns:
        length = max((len(str(c.value)) if c.value is not None else 0) for c in col_cells)
        col_letter = get_column_letter(col_cells[0].column)
        ws.column_dimensions[col_letter].width = min(max(length + 2, 10), 60)


def _write_sheet(ws, rows, columnas, titulo_color):
    ws.sheet_view.showGridLines = False
    header_font = Font(bold=True, color='FFFFFF', name='Arial')
    header_fill = PatternFill('solid', fgColor=titulo_color)
    for j, col in enumerate(columnas, start=1):
        c = ws.cell(row=1, column=j, value=col.replace('_', ' ').title())
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal='center')
    for i, row in enumerate(rows, start=2):
        for j, col in enumerate(columnas, start=1):
            val = row.get(col, '')
            ws.cell(row=i, column=j, value=val).font = Font(name='Arial', size=10)
    _autosize(ws)
    ws.freeze_panes = 'A2'


def build_report_xlsx(cambios, pendientes, diagnostico_archivos=None, errores_reconocidos=None, retiradas=None, avisos=None):
    wb = Workbook()

    ws0 = wb.active
    ws0.title = 'Errores reconocidos'
    columnas0 = ['nro', 'tabla', 'campo', 'valor_observado', 'coerror',
                 'estado', 'accion_realizada', 'campo_clave', 'descripcion_error']
    _write_sheet(ws0, errores_reconocidos or [], columnas0, '6A1B9A')

    ws1 = wb.create_sheet('Cambios aplicados')
    columnas1 = ['ok', 'numdoc', 'tabla_ajustada', 'producto', 'laboratorio',
                 'codigo_antes', 'codigo_despues',
                 'monto_antes', 'monto_despues', 'delta',
                 'gasto_farmacia_antes', 'gasto_farmacia_despues',
                 'total_gastos_antes', 'total_gastos_despues',
                 'base_imponible_dfac', 'orden_antes', 'orden_despues', 'motivo']
    _write_sheet(ws1, cambios, columnas1, '2E7D32')

    ws2 = wb.create_sheet('Pendientes revision manual')
    columnas2 = ['numdoc', 'corr_prestacion', 'corr_producto', 'codigo_invalido',
                 'descripcion', 'monto_unitario', 'cantidad', 'candidatos']
    _write_sheet(ws2, pendientes, columnas2, 'C62828')

    if avisos:
        # va como SEGUNDA hoja (justo despues de "Errores reconocidos") para que se vea
        wsa = wb.create_sheet('AVISOS de codigos', 1)
        columnasa = ['lote', 'factura', 'tipo', 'codigo_observado', 'coerror', 'dato_en_trama', 'nro_linea_excel']
        _write_sheet(wsa, avisos, columnasa, 'C62828')

    if retiradas:
        wsr = wb.create_sheet('Facturas retiradas')
        columnasr = ['lote', 'factura', 'codigo_observado', 'motivo', 'nro_linea_excel', 'lineas_retiradas']
        _write_sheet(wsr, retiradas, columnasr, 'EF6C00')

    ws4 = wb.create_sheet('Diagnostico de archivos')
    columnas4 = ['archivo', 'tabla_detectada', 'num_lineas', 'incluido_en_salida']
    _write_sheet(ws4, diagnostico_archivos or [], columnas4, '1565C0')

    ws3 = wb.create_sheet('Resumen')
    ws3.sheet_view.showGridLines = False
    ws3['A1'] = 'Corrector de tramas TEDEF - Resumen de ejecucion'
    ws3['A1'].font = Font(bold=True, size=14, name='Arial')
    ws3['A3'] = 'Fecha de ejecucion:'
    ws3['B3'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ws3['A4'] = 'Errores en el Excel de entrada:'
    ws3['B4'] = len(errores_reconocidos or [])
    ws3['A5'] = 'Errores reconocidos por la herramienta:'
    ws3['B5'] = len([e for e in (errores_reconocidos or []) if e.get('estado') != 'No reconocido'])
    ws3['A6'] = 'Total de cambios aplicados:'
    ws3['B6'] = len([c for c in cambios if c.get('ok')])
    ws3['A7'] = 'Total de casos pendientes de revision manual:'
    ws3['B7'] = len(pendientes)
    ws3['A8'] = 'Archivos leidos del ZIP de entrada:'
    ws3['B8'] = len(diagnostico_archivos or [])
    ws3['A9'] = 'Archivos NO reconocidos (revisar hoja Diagnostico):'
    ws3['B9'] = len([d for d in (diagnostico_archivos or [])
                      if 'NO RECONOCIDO' in str(d.get('tabla_detectada', ''))])
    for r in range(3, 10):
        ws3.cell(row=r, column=1).font = Font(bold=True, name='Arial')
    ws3.column_dimensions['A'].width = 46
    ws3.column_dimensions['B'].width = 30

    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
