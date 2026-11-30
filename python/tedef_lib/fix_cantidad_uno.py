"""Opcion 'cantidad 1 x monto' para multiplicaciones sin solucion.

Caso: Cantidad x Monto Unitario no cuadra con el Monto Presentado (fuera de
+/-0.25, coError 4030/3030/4105/3105) y el Monto Presentado NO se puede mover
porque DFAC (siempre intocable) ya lo fija -p.ej. factura exonerada- y ningun
Monto Unitario de 2 decimales lo arregla (el precio real tiene mas decimales:
252.92 / 60 = 4.2153, que el sistema de facturacion redondea a 4.22).

La unica salida que cuadra EXACTA sin tocar DFAC es lo que hace facturacion al
regenerar la factura: Cantidad = 1 y Monto Unitario = Monto Presentado.

Esto PIERDE la cantidad real (60 unidades pasan a 1), por eso:
  - es una opcion APAGADA por defecto (cantidad_uno=False en run());
  - solo toca lineas que, tras todas las demas correcciones, siguen fuera de
    tolerancia por linea;
  - cada cambio queda en el reporte con la cantidad original.
"""
from . import specs as S
from .fixedwidth import get_field, set_field, num, money
from .matcher import lines_for_numdoc

MARGEN = 0.25


def _fmt_cantidad(spec, campo, valor, original):
    ancho = spec[campo][1]
    if '.' in original.strip():
        return f"{valor:.2f}".rjust(ancho)
    return str(int(valor)).rjust(ancho)


def aplicar_cantidad_uno(lote, reporte):
    """Devuelve la lista de (numdoc, tabla, producto, cant_antes, unit_antes, monto)."""
    date_lines = lote.get_lines('DATE')
    aplicados = []
    for spec, nombre, campo_cant, campo_cod in ((S.DFAR, 'DFAR', 'CantidadVenta', 'CodigoProducto'),
                                                 (S.DSER, 'DSER', 'NumVeces', 'CodClasificacion')):
        lines = lote.get_lines(nombre)
        numdocs = sorted({get_field(l, S.DATE, 'NumDocPago').strip() for l in date_lines})
        for numdoc in numdocs:
            for i in lines_for_numdoc(lines, spec, numdoc):
                cant_txt = get_field(lines[i], spec, campo_cant)
                cant = num(cant_txt)
                unit = num(get_field(lines[i], spec, 'MontoUnitario'))
                pres = num(get_field(lines[i], spec, 'MontoPresentado'))
                desv = round(pres - round(cant * unit, 2), 2)
                if abs(desv) <= MARGEN + 1e-9 or pres <= 0 or abs(cant - 1) < 1e-9:
                    continue
                lines[i] = set_field(lines[i], spec, campo_cant, _fmt_cantidad(spec, campo_cant, 1, cant_txt))
                lines[i] = set_field(lines[i], spec, 'MontoUnitario', money(pres, spec['MontoUnitario'][1]))
                codigo = get_field(lines[i], spec, campo_cod).strip()
                tabla = 'Tabla 4 - Farmacia' if nombre == 'DFAR' else 'Tabla 3 - Servicios'
                msg = (
                    f"Opcion 'cantidad 1 x monto' (activada por el usuario): {codigo} ({tabla}) no cuadraba "
                    f"en Cantidad x Monto Unitario ({cant:g} x {unit:.2f} = {round(cant * unit, 2):.2f}, "
                    f"Monto Presentado {pres:.2f}, desviacion {desv:+.2f}) y el Monto Presentado no se podia "
                    f"mover (DFAC es fijo). Se dejo Cantidad = 1 y Monto Unitario = {pres:.2f}. "
                    f"CANTIDAD ORIGINAL: {cant:g}. Monto Presentado y DFAC no cambian."
                )
                reporte.append({
                    'ok': True, 'numdoc': numdoc, 'tabla_ajustada': f"{nombre} ({tabla} - cantidad 1 x monto)",
                    'producto': codigo, 'monto_antes': f"{cant:g} x {unit:.2f}",
                    'monto_despues': f"1 x {pres:.2f}", 'delta': '0.00', 'motivo': msg,
                })
                aplicados.append((numdoc, tabla, codigo, cant, unit, pres))
    return aplicados
