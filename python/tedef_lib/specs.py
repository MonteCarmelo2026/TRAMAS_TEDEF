# -*- coding: utf-8 -*-
"""
specs.py
Especificaciones de posiciones de campo (ancho fijo) para las tablas del
Modelo TEDEF IP - IPRESS - IAFAS (Anexo 3.1, version 1.1).

Cada spec es un diccionario:
    { 'nombre_campo': (posicion_inicial_1_indexada, longitud) }

Las longitudes totales de línea sirven para autodetectar el tipo de tabla
cuando el nombre del archivo no lo deja claro.
"""

# ---------------------------------------------------------------------
# TABLA 1: CABECERA DEL DOCUMENTO FACTURADOR  (DFAC)
# ---------------------------------------------------------------------
DFAC_LEN = 242
DFAC = {
    'FechaEnvio': (1, 8),
    'HoraEnvio': (9, 6),
    'NumeroLote': (15, 7),
    'CodigoIAFAS': (22, 5),
    'RUC': (27, 11),
    'CodigoIPRESS': (38, 8),
    'TipoDocPago': (46, 2),
    'NumDocPago': (48, 12),
    'FechaEmision': (60, 8),
    'Producto': (68, 5),
    'CantPrestaciones': (73, 5),
    'MecanismoPago': (78, 2),
    'SubTipoMecPago': (80, 3),
    'MontoPrePactado': (83, 12),
    'FechaInicioPeriodoPrePactado': (95, 8),
    'TipoMoneda': (103, 1),
    'MontoExoneradoIGV': (104, 12),
    'TotalCopagoFijoAfecto': (116, 12),
    'TotalCopagoFijoExonerado': (128, 12),
    'TotalCopagoVariableAfecto': (140, 12),
    'TotalCopagoVariableExonerado': (152, 12),
    'BaseImponible': (164, 12),
    'IGV': (176, 12),
    'MontoTotalFacturado': (188, 12),
    'TipoIdentificacionNota': (200, 1),
    'NumeroNota': (201, 12),
    'MontoNota': (213, 12),
    'FechaNota': (225, 8),
    'MotivoNota': (233, 1),
    'FechaPrimerEnvio': (234, 8),
    'IndicadorFacturaGlobal': (242, 1),
}

# ---------------------------------------------------------------------
# TABLA 2: CARACTERISTICAS GENERALES DE LA PRESTACION  (DATE)
# ---------------------------------------------------------------------
DATE_LEN = 410
DATE = {
    'RUC': (1, 11),
    'CodIPRESS': (12, 8),
    'TipoDocPago': (20, 2),
    'NumDocPago': (22, 12),
    'CorrelativoPrestacion': (34, 5),
    'CodigoPrestacionInterno': (39, 10),
    'TipoAfiliacion': (49, 1),
    'CodigoAsegurado': (50, 20),
    'TipoDocId': (70, 1),
    'NumDocId': (71, 15),
    'NumHistoriaClinica': (86, 8),
    'DocAutorizacion': (94, 2),
    'NumDocAutorizacion': (96, 20),
    'SegundoDocAutorizacion': (116, 2),
    'NumSegundoDocAutorizacion': (118, 20),
    'TipoCobertura': (138, 1),
    'SubtipoCobertura': (139, 4),
    'PrimerDiag': (143, 5),
    'SegundoDiag': (148, 5),
    'TercerDiag': (153, 5),
    'FechaPrestacion': (158, 8),
    'HoraInicio': (166, 6),
    'TipoProfesional': (172, 2),
    'NumColegiatura': (174, 6),
    'TipoDocIdProf': (180, 1),
    'NumDocIdProf': (181, 15),
    'RucEntidadReferencia': (196, 11),
    'FechaTransferencia': (207, 8),
    'HoraTransferencia': (215, 6),
    'TipoHospitalizacion': (221, 1),
    'FechaIngresoHosp': (222, 8),
    'FechaEgresoHosp': (230, 8),
    'TipoEgresoHosp': (238, 2),
    'DiasEstanciaFacturable': (240, 3),
    'GastoHonorarios': (243, 12),
    'GastoOdontologico': (255, 12),
    'GastoHoteleria': (267, 12),
    'GastoLab': (279, 12),
    'GastoImagenes': (291, 12),
    'GastoFarmacia': (303, 12),
    'GastoProtesis': (315, 12),
    'GastoExoneradoIGV': (327, 12),
    'OtrosGastos': (339, 12),
    'CopagoFijoAfecto': (351, 12),
    'CopagoFijoExonerado': (363, 12),
    'CopagoVariableAfecto': (375, 12),
    'CopagoVariableExonerado': (387, 12),
    'TotalGastosCubiertos': (399, 12),
}

# ---------------------------------------------------------------------
# TABLA 3: DETALLE DE LOS PROCEDIMIENTOS Y SERVICIOS  (DSER)
# ---------------------------------------------------------------------
DSER_LEN = 244
DSER = {
    'RUC': (1, 11),
    'CodIPRESS': (12, 8),
    'TipoDocPago': (20, 2),
    'NumDocPago': (22, 12),
    'CorrelativoPrestacion': (34, 5),
    'CorrelativoServicio': (39, 4),
    'CodTipoProcedimiento': (43, 2),
    'CodClasificacion': (45, 10),
    'DescripcionServicio': (55, 70),
    'FechaProcedimiento': (125, 8),
    'TipoProfesional': (133, 2),
    'NumColegiatura': (135, 6),
    'TipoDocIdProf': (141, 1),
    'NumDocIdProf': (142, 15),
    'NumVeces': (157, 5),
    'MontoUnitario': (162, 12),
    'CopagoVariable': (174, 12),
    'CopagoFijo': (186, 12),
    'MontoPresentado': (198, 12),
    'MontoNoCubierto': (210, 12),
    'DiagnosticoAsociado': (222, 5),
    'ServicioExento': (227, 1),
    'CodRubro': (228, 2),
    'CantidadPrescrita': (230, 5),
    'ResultadoProcedimiento': (235, 10),
}

# ---------------------------------------------------------------------
# TABLA 4: DETALLE DE LOS PRODUCTOS DE FARMACIA  (DFAR)
# ---------------------------------------------------------------------
DFAR_LEN = 146
DFAR = {
    'RUC': (1, 11),
    'CodIPRESS': (12, 8),
    'TipoDocPago': (20, 2),
    'NumDocPago': (22, 12),
    'CorrelativoPrestacion': (34, 5),
    'CorrelativoProducto': (39, 4),
    'TipoProducto': (43, 1),
    'Catalogo': (44, 1),
    'CodigoProducto': (45, 13),
    'FechaDispensacion': (58, 8),
    'CantidadVenta': (66, 7),
    'TipoUnidad': (73, 1),
    'MontoUnitario': (74, 12),
    'CopagoProducto': (86, 12),
    'MontoPresentado': (98, 12),
    'MontoNoCubierto': (110, 12),
    'DiagnosticoAsociado': (122, 5),
    'ProductoExento': (127, 1),
    'GuiaFarmacia': (128, 12),
    'CantidadPrescrita': (140, 7),
}

# ---------------------------------------------------------------------
# TABLA 7: TABLA DE DIAGNOSTICOS DE LA PRESTACION  (DDIA)
# ---------------------------------------------------------------------
DDIA_LEN = 49
DDIA = {
    'RUC': (1, 11),
    'CodIPRESS': (12, 8),
    'TipoDocPago': (20, 2),
    'NumDocPago': (22, 12),
    'CorrelativoPrestacion': (34, 5),
    'CorrelativoDiagnostico': (39, 4),
    'IdentificadorDiagnostico': (43, 1),
    'TipoDiagnostico': (44, 1),
    'CodigoDiagnostico': (45, 5),
}

TABLE_SPECS = {
    'DFAC': {'fields': DFAC, 'length': DFAC_LEN, 'label': 'Tabla 1 - Cabecera del documento facturador'},
    'DATE': {'fields': DATE, 'length': DATE_LEN, 'label': 'Tabla 2 - Caracteristicas generales de la prestacion'},
    'DSER': {'fields': DSER, 'length': DSER_LEN, 'label': 'Tabla 3 - Detalle de procedimientos y servicios'},
    'DFAR': {'fields': DFAR, 'length': DFAR_LEN, 'label': 'Tabla 4 - Detalle de productos de farmacia'},
    'DDIA': {'fields': DDIA, 'length': DDIA_LEN, 'label': 'Tabla 7 - Tabla de diagnosticos de la prestacion'},
}

# Campo "ancla" (Tipo Documento de Pago) usado para validar, por
# estructura, una tabla detectada solo por longitud de linea (cuando el
# nombre de archivo no da ninguna pista). Sirve tambien quando las lineas
# llegan con los espacios finales recortados.
ANCHOR_FIELD = {
    'DFAC': (46, 2),
    'DATE': (20, 2),
    'DSER': (20, 2),
    'DFAR': (20, 2),
    'DDIA': (20, 2),
}
VALID_TIPO_DOC_PAGO = {'01', '02', '03', '04', '05', '09', '10', '11', '99'}

# Cuanto se tolera que una linea venga MAS CORTA que el largo oficial de
# la tabla (tipico cuando el exportador recorta espacios finales de
# campos opcionales en blanco al final del registro).
TOLERANCIA_LARGO_LINEA = 20


# Palabras clave para reconocer la tabla a partir del nombre de archivo.
# Se buscan como "palabra completa" dentro del nombre (separadas por
# guiones, guion bajo, punto o numeros) para tolerar variaciones de
# nombre entre distintos sistemas de facturacion.
FILENAME_HINTS = {
    'DFAC': ['dfac', 'factura', 'facturador', 'cabecera', 'tabla1', 't1'],
    'DATE': ['date', 'atencion', 'prestacion', 'general', 'tabla2', 't2'],
    'DSER': ['dser', 'servicio', 'procedimiento', 'tabla3', 't3'],
    'DFAR': ['dfar', 'farmacia', 'producto', 'tabla4', 't4'],
    'DODO': ['dodo', 'odonto', 'tabla5', 't5'],
    'DCAM': ['dcam', 'adicional', 'tabla6', 't6'],
    'DDIA': ['ddia', 'diagnostico', 'tabla7', 't7'],
    'DACT': ['dact', 'actividad', 'preventiv', 'vacuna', 'tabla8', 't8'],
}


# Palabras clave para reconocer la tabla a partir del texto libre de la
# columna "Tabla" del Excel de errores de SUSALUD / IAFAS.
ERROR_TABLE_HINTS = {
    'DFAC': ['factura'],
    'DATE': ['atencion', 'prestacion', 'general'],
    'DSER': ['servicio', 'procedimiento'],
    'DFAR': ['farmacia'],
    'DDIA': ['diagnostico'],
}
