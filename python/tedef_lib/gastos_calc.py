# -*- coding: utf-8 -*-
"""
gastos_calc.py

Logica compartida para calcular/recalcular los campos "Gasto por..." de
Tabla 2 (DATE) a partir de la suma real de Tabla 3 (DSER) y Tabla 4
(DFAR). Vive en un modulo aparte (sin depender de fix_base_imponible ni
de fix_tolerancia_monto) para que los tres modulos de correccion puedan
usarla sin crear una dependencia circular entre ellos.

PRINCIPIO CLAVE: cada vez que se modifica un Monto Presentado / Monto No
Cubierto de Tabla 3 o Tabla 4, el/los campos de gasto de Tabla 2
afectados se deben RECALCULAR por completo desde la suma real (no
incrementar por el delta puntual del cambio). Si se incrementa por delta
y el campo de Tabla 2 YA estaba mal por una inconsistencia previa (no
reportada en esa ronda de errores), el incremento puntual arrastra o
incluso agrava ese error en vez de corregirlo de raiz.
"""
import re
import unicodedata

from . import specs as S
from .fixedwidth import get_field, set_field, num, money
from .matcher import find_single_record, lines_for_numdoc

# palabra clave (sin tildes, minuscula) -> (campo de Tabla 2, rubros de
# Tabla 3 que le corresponden -None = cualquier rubro-, incluir Tabla 4
# farmacia, valor de Servicio/Producto Exento que se debe sumar:
# 'A' = afecto a IGV, 'D' = exonerado de IGV)
CAMPO_GASTO_MAP = [
    ('examenes auxiliares de laboratorio', ('GastoLab', {'04'}, False, 'A')),
    ('examenes auxiliares por imagenes', ('GastoImagenes', {'06', '10'}, False, 'A')),
    ('procedimientos odontologicos', ('GastoOdontologico', {'13'}, False, 'A')),
    ('hoteleria', ('GastoHoteleria', {'01', '03'}, False, 'A')),
    ('farmacia e insumos', ('GastoFarmacia', {'05'}, True, 'A')),
    ('protesis', ('GastoProtesis', {'14'}, False, 'A')),
    # 'otros gastos' (grupo contable 9, campo 43) es una categoria RESIDUAL
    # ("prestaciones de salud distintas a las senaladas antes") en el Anexo
    # TEDEF: no hay ningun CodRubro confirmado que le pertenezca en firme.
    # Se deja el conjunto de rubros VACIO a proposito: sin evidencia
    # confirmada de que rubro alimenta este campo, es mas seguro que la
    # herramienta calcule 0 (y deje el campo intacto si no hay error
    # reportado sobre el) a que adivine y rompa una clasificacion correcta.
    ('otros gastos', ('OtrosGastos', set(), False, 'A')),
    ('honorarios y procedimientos', ('GastoHonorarios', {'02', '07', '08', '09', '11', '12'}, False, 'A')),
    # campo 42: suma TODOS los rubros de T3 + T4 marcados como exonerados
    # de IGV ('D'), no solo un rubro especifico (coError 2108).
    ('exonerad', ('GastoExoneradoIGV', None, True, 'D')),
]

CAMPOS_GASTO_A_RECALCULAR = [datos for _, datos in CAMPO_GASTO_MAP]

# CodRubro de Tabla 3 que NO se pueden clasificar de forma segura solo con
# el codigo: se ha visto usarse para servicios de naturaleza MUY distinta
# en prestaciones reales del mismo establecimiento. Rubro '15' es el caso
# confirmado: en una prestacion, "ABLACION DE UNA VERRUGA" y "CRIOTERAPIA -
# TERMOCAUTERIZACION CON NITROGENO LIQUIDO" (procedimientos quirurgicos
# menores) van a GastoHonorarios; en OTRA prestacion del mismo lote/
# establecimiento, "OBSERVACION 1 - 3 HRS." (estancia/vigilancia clinica,
# no un procedimiento) con el MISMO rubro '15' va a GastoHoteleria. No hay
# forma de distinguir un caso del otro solo con el CodRubro -depende de la
# naturaleza real del servicio (su Descripcion), que esta herramienta no
# esta en condiciones de interpretar clinicamente con certeza.
#
# Por eso, en vez de adivinar (que ya causo un error real: invertir dos
# campos que estaban bien), los campos que ese rubro podria afectar NUNCA
# se auto-clasifican (ver CAMPOS_AMBIGUOS_POR_RUBRO y
# recalcular_gastos_prestacion mas abajo) y fix_gastos_tabla2.py los
# reporta para confirmacion manual, mostrando la(s) linea(s) ambigua(s)
# para que la persona decida con el contexto clinico que la herramienta
# no tiene.
#
# OJO: esto es DELIBERADAMENTE quirurgico, solo para los campos que ese
# rubro podria afectar -NO para toda la prestacion. La primera version de
# este chequeo dejaba la prestacion ENTERA intacta, lo cual causo un bug
# real distinto: al ajustar Base Imponible por 1 centimo en el producto de
# farmacia de una prestacion que TAMBIEN tenia una linea de rubro 15, el
# campo GastoFarmacia (que no tiene nada que ver con la ambiguedad
# Honorarios/Hoteleria) se quedo sin actualizar, generando un descuadre
# nuevo (coError 2088/2106) que antes no existia.
RUBROS_AMBIGUOS = {'15'}

# rubro ambiguo -> campos de Tabla 2 que ese rubro podria afectar (y que
# por eso NUNCA se recalculan automaticamente si el rubro esta presente).
# Cualquier otro campo (Farmacia, Laboratorio, Imagenes, Odontologico,
# Protesis, Exonerado, Otros Gastos) se sigue recalculando con normalidad,
# porque esos rubros SI estan confirmados y no dependen de esta ambiguedad.
CAMPOS_AMBIGUOS_POR_RUBRO = {
    '15': {'GastoHonorarios', 'GastoHoteleria'},
}


def campos_a_no_tocar(numdoc, dser_lines, resueltos=None):
    """Union de los campos de Tabla 2 que no se deben recalcular para esta
    prestacion: por tener linea(s) de Tabla 3 con rubro ambiguo QUE NO SE
    PUDO RESOLVER -ni individualmente (SERVICIOS_AMBIGUOS_RESUELTOS) ni
    por evidencia del lote (resolver_ambiguos_por_lote)-, o por tener
    servicios con clasificacion CONFIRMADA-INCORRECTA sin alternativa
    todavia (SERVICIOS_BLOQUEADOS). Vacio si no hay ninguna."""
    resueltos = resueltos or {}
    campos = set()
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        desc = get_field(dser_lines[i], S.DSER, 'DescripcionServicio')
        bloqueado = _servicio_bloqueado(desc)
        if bloqueado is not None:
            campos |= bloqueado
            continue
        rubro = get_field(dser_lines[i], S.DSER, 'CodRubro').strip()
        if rubro not in CAMPOS_AMBIGUOS_POR_RUBRO:
            continue
        if _resolucion_individual(desc) is not None:
            continue  # esta linea especifica ya tiene resolucion individual confirmada
        if resueltos.get(rubro) is not None:
            continue  # el rubro entero ya se resolvio con evidencia del lote
        campos |= CAMPOS_AMBIGUOS_POR_RUBRO[rubro]
    return campos


def _campo_por_nombre(nombre_campo):
    for _, datos in CAMPO_GASTO_MAP:
        if datos[0] == nombre_campo:
            return datos
    return None


def resolver_ambiguos_por_lote(date_lines, dser_lines, dfar_lines):
    """Para cada rubro AMBIGUO (ver RUBROS_AMBIGUOS), intenta inferir a que
    campo de Tabla 2 pertenece EN ESTE LOTE especifico -no en general-,
    buscando evidencia en OTRAS prestaciones del mismo lote que tengan ese
    rubro: si el monto de ese rubro, sumado a la suma confirmada de
    exactamente UNO de los campos candidatos, reproduce EXACTAMENTE el
    valor que esa prestacion ya declara en Tabla 2 (y el otro campo
    candidato cuadra sin el), es evidencia de que asi es como este
    establecimiento clasifica ese rubro.

    Si TODAS las prestaciones de evidencia del lote coinciden en el mismo
    destino, se usa ese destino (misma convencion del establecimiento en
    todo el lote). Si hay conflicto entre prestaciones del mismo lote, o
    no hay ninguna evidencia utilizable, ese rubro queda SIN resolver
    (None) y se sigue bloqueando/reportando para revision manual -nunca
    se adivina a ciegas.

    Devuelve {rubro: nombre_de_campo_o_None}.
    """
    numdocs = sorted({get_field(l, S.DATE, 'NumDocPago').strip() for l in date_lines})
    resultado = {}
    for rubro, candidatos in CAMPOS_AMBIGUOS_POR_RUBRO.items():
        votos = set()
        for numdoc in numdocs:
            voto = _voto_prestacion(numdoc, rubro, candidatos, date_lines, dser_lines, dfar_lines)
            if voto:
                votos.add(voto)
        resultado[rubro] = votos.pop() if len(votos) == 1 else None
    return resultado


def _voto_prestacion(numdoc, rubro, candidatos, date_lines, dser_lines, dfar_lines):
    """Evidencia de UNA prestacion sobre a que campo de Tabla 2 pertenece un
    rubro ambiguo: el campo candidato que, sumando el monto de ese rubro a
    su suma confirmada, reproduce EXACTAMENTE lo que la prestacion ya
    declara (y que no cuadraria sin el rubro). None si no hay evidencia."""
    i2 = find_single_record(date_lines, S.DATE, numdoc)
    if i2 is None:
        return None
    monto_rubro = 0.0
    tiene_rubro = False
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        linea = dser_lines[i]
        if get_field(linea, S.DSER, 'CodRubro').strip() == rubro:
            tiene_rubro = True
            presentado = num(get_field(linea, S.DSER, 'MontoPresentado'))
            no_cubierto = num(get_field(linea, S.DSER, 'MontoNoCubierto'))
            monto_rubro += presentado - no_cubierto
    if not tiene_rubro or abs(monto_rubro) < 0.005:
        return None
    for campo in candidatos:
        datos = _campo_por_nombre(campo)
        if datos is None:
            continue
        _, rubros_confirmados, incluir_t4, exento_flag = datos
        confirmado = calcular_suma_real(numdoc, rubros_confirmados, incluir_t4,
                                         dser_lines, dfar_lines, exento_flag, campo_nombre=campo)
        actual = num(get_field(date_lines[i2], S.DATE, campo))
        # esta prestacion es evidencia utilizable solo si el campo
        # candidato cuadra EXACTAMENTE incluyendo el rubro ambiguo
        # (y no cuadraria sin el) - si no, es una prestacion con
        # su propio error sin resolver, no evidencia confiable.
        if abs(actual - (confirmado + monto_rubro)) < 0.01 and abs(actual - confirmado) >= 0.01:
            return campo
    return None


def resolver_ambiguos_para_prestacion(numdoc, date_lines, dser_lines, dfar_lines):
    """Como resolver_ambiguos_por_lote, pero para una prestacion concreta:
    si el lote no da una resolucion unica para un rubro ambiguo, se usa la
    evidencia de la PROPIA prestacion (su Tabla 2 ya declara ese rubro dentro
    de un campo, con suma exacta). Solo se usa cuando esa prestacion
    reproduce exactamente el total con ese rubro; si no, sigue sin resolver
    (None) y el campo queda bloqueado como antes."""
    resueltos = resolver_ambiguos_por_lote(date_lines, dser_lines, dfar_lines)
    for rubro, candidatos in CAMPOS_AMBIGUOS_POR_RUBRO.items():
        if resueltos.get(rubro) is None:
            voto = _voto_prestacion(numdoc, rubro, candidatos, date_lines, dser_lines, dfar_lines)
            if voto:
                resueltos[rubro] = voto
    return resueltos


def _sin_tildes(s):
    s = str(s or '')
    return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')


def _norm(s):
    return re.sub(r'\s+', ' ', _sin_tildes(s)).strip().lower()


def identificar_campo(campo_txt):
    campo_norm = _norm(campo_txt)
    for clave, datos in CAMPO_GASTO_MAP:
        if clave in campo_norm:
            return datos
    return None


def items_ambiguos_prestacion(numdoc, dser_lines):
    """Devuelve una lista de descripciones legibles de las lineas de Tabla 3
    de una prestacion cuyo CodRubro esta en RUBROS_AMBIGUOS -no se puede
    determinar con certeza a que campo "Gasto por..." de Tabla 2
    pertenecen solo con el codigo. Lista vacia si no hay ninguna."""
    items = []
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        linea = dser_lines[i]
        rubro = get_field(linea, S.DSER, 'CodRubro').strip()
        if rubro in RUBROS_AMBIGUOS:
            desc = get_field(linea, S.DSER, 'DescripcionServicio').strip()
            monto = num(get_field(linea, S.DSER, 'MontoPresentado'))
            items.append(f"'{desc}' (Tabla 3, rubro {rubro}, S/ {monto:.2f})")
    return items


# Servicios especificos con un CodRubro "confirmado"/no-ambiguo (por eso
# NO estan en RUBROS_AMBIGUOS) pero cuya clasificacion resultante YA SE
# CONFIRMO, con un rechazo real (no una suposicion), que NO es la que
# espera el validador -y todavia no se sabe cual es la correcta. Distinto
# de SERVICIOS_AMBIGUOS_RESUELTOS (que indica a que campo SI resuelve):
# esto es una lista de "no tocar, pendiente de que se confirme la
# clasificacion real", para no repetir a ciegas un ajuste que ya se sabe
# que se rechaza.
#
# Caso confirmado: "POLISOMNOGRAFIA - ESTUDIO DE SUENO COMPUTARIZADO
# INCLUYE CONSULTA" (rubro '10', prestacion F00500004682, lote 1000793).
# Por catalogo oficial, rubro 10 = "Examenes auxiliares y/o especiales
# (imagenes)" -> deberia ir a GastoImagenes sin ambiguedad. Pero se
# confirmo DOS VECES con un rechazo real del validador (coError 2101 y
# 2105 sobre el archivo YA corregido con esa clasificacion) que
# GastoImagenes=1714.39 / GastoHonorarios=45.00 tampoco es correcto. No
# hay evidencia de cual es la clasificacion real (podria ser Hoteleria,
# por el tiempo de monitoreo/pernocte, u Otros Gastos), asi que se
# bloquea en vez de repetir la misma correccion rechazada en cada ronda.
SERVICIOS_BLOQUEADOS = {}


def _servicio_bloqueado(descripcion):
    return SERVICIOS_BLOQUEADOS.get(_norm(descripcion))


def items_bloqueados_prestacion(numdoc, dser_lines):
    """Igual que items_ambiguos_prestacion pero para SERVICIOS_BLOQUEADOS
    (servicios con clasificacion confirmada-incorrecta, no solo
    ambigua)."""
    items = []
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        linea = dser_lines[i]
        desc = get_field(linea, S.DSER, 'DescripcionServicio').strip()
        if _servicio_bloqueado(desc) is not None:
            monto = num(get_field(linea, S.DSER, 'MontoPresentado'))
            items.append(f"'{desc}' (Tabla 3, S/ {monto:.2f}) - clasificacion ya rechazada, pendiente de confirmar")
    return items


# Resoluciones INDIVIDUALES de servicios con rubro ambiguo, confirmadas
# con evidencia real -mas precisas que resolver_ambiguos_por_lote (que
# resuelve el rubro entero en bloque): permiten que, DENTRO de la misma
# prestacion, unos items del rubro ambiguo vayan a un campo y otros a
# otro. Se identifican por DescripcionServicio normalizada (sin tildes,
# minusculas, espacios colapsados).
SERVICIOS_AMBIGUOS_RESUELTOS = {
    # rubro '15': "TOPOGRAFIA CORNEAL COMPUTARIZADA" -> GastoImagenes
    # (grupo 5). Es literalmente un estudio de imagen de la cornea (crea
    # un mapa/imagen topografica), a diferencia de Tonometria, Paquimetria,
    # Test de Schirmer, Oftalmoscopia, Refraccion y Test de Ishihara (todas
    # pruebas funcionales con instrumento, sin generar una imagen) que se
    # quedan en GastoHonorarios. Confirmado con evidencia real: en una
    # ejecucion previa de la prestacion F00500004530, GastoImagenes ya
    # traia exactamente 111.30 -el monto de este servicio solo, separado
    # del resto de items del mismo rubro que se quedaron en
    # GastoHonorarios (326.06)- antes de que una version anterior de esta
    # herramienta (que todavia no protegia GastoImagenes de la ambiguedad)
    # lo reseteara a 0.00 sin darse cuenta de que ya estaba bien.
    'topografia corneal computarizada': 'GastoImagenes',

    # rubro '15': "OBSERVACION 3 PRIMERAS HORAS (POR HORA)" (cod. 100407) ->
    # GastoHoteleria (grupo 3, "Hoteleria, Servicio Clinico y Topico").
    # Confirmado por el propio validador: lote 1000915, F00500005839, coError
    # 2103 sobre el campo 37 (Gasto por Hoteleria, Servicio Clinico y Topico)
    # declarado 0.00: exige que ese campo sea igual a la sumatoria de los
    # servicios agrupados en el grupo 3, y el unico servicio de la prestacion
    # fuera de Honorarios era esta observacion (S/ 50.00).
    'observacion 3 primeras horas (por hora)': 'GastoHoteleria',

    # Los siguientes 6 servicios de rubro '15' quedan confirmados como
    # GastoHonorarios (grupo 1, "procedimientos medicos o quirurgicos"):
    # son pruebas FUNCIONALES realizadas directamente por el medico con un
    # instrumento (tonometro, tiras de Schirmer, oftalmoscopio,
    # foroptero/refractometro, laminas de Ishihara) -no generan una imagen
    # almacenable, a diferencia de la topografia-. Evidencia real: el
    # campo GastoHonorarios de F00500004530 ya declaraba 326.06 = consulta
    # (44.99) + estos 6 items (281.06/281.07 con redondeo) de forma
    # consistente y SIN incluir la topografia, tanto antes como despues de
    # separar esta ultima a Imagenes -es decir, la propia IPRESS ya los
    # tenia agrupados asi.
    'tonometria': 'GastoHonorarios',
    'paquimetria': 'GastoHonorarios',
    'test de schirmer': 'GastoHonorarios',
    'oftalmoscopia indirecta': 'GastoHonorarios',
    'refraccion - medicion de la vision -': 'GastoHonorarios',
    'test de ishihara': 'GastoHonorarios',
    # Confirmados con el mismo patron (misma IPRESS, mismo paquete de
    # examenes oftalmologicos, rubro 15, mismo tipo de prueba funcional
    # sin generar imagen): "TEST DE ESTEREOPSIA" (percepcion de
    # profundidad), "BALANCE MUSCULAR" (evaluacion de musculos oculares) y
    # "EJERCICIOS ORTOPTICOS" (terapia visual) tambien son procedimientos
    # realizados directamente por el especialista, no estudios de imagen.
    'test de estereopsia': 'GastoHonorarios',
    'balance muscular': 'GastoHonorarios',
    'ejercicios ortopticos. c sesion': 'GastoHonorarios',
    # Mismo patron con neumologia: "ESPIROMETRIA..." es una prueba
    # FUNCIONAL de capacidad pulmonar realizada con un instrumento
    # (espirometro), no genera una imagen -analoga a Tonometria/
    # Paquimetria/etc. en oftalmologia-, asi que va a Honorarios.
    'espirometria, que incluye capac.vital, flujo en 1 seg, flujo en tre 25': 'GastoHonorarios',
    # Variante de texto ligeramente distinta del mismo servicio
    # (Espirometria) vista en otro lote -mismo servicio, truncado/tipeado
    # de forma un poco diferente ("incluya" en vez de "incluye", etc.).
    'espirometria, que incluya capac.vital, flujo en 1seg, flujo entre 25%-': 'GastoHonorarios',
    # "VOLUMENES PULMONARES. INCLUYE CONSULTA." y "DIFUSION PULMONAR":
    # mismo patron -pruebas de funcion pulmonar realizadas con
    # instrumento (espirometro/pletismografo), no generan una imagen ->
    # GastoHonorarios. Confirmado matematicamente: GastoHonorarios de la
    # prestacion F00500004849 ya coincidia exactamente (647.55) con la
    # suma de estos 4 servicios (incluyendo estos dos) antes de tocar
    # nada, consistente con el resto de pruebas de funcion respiratoria/
    # ocular ya confirmadas.
    'volumenes pulmonares. incluye consulta.': 'GastoHonorarios',
    'difusion pulmonar': 'GastoHonorarios',

    # "POLISOMNOGRAFIA - ESTUDIO DE SUENO COMPUTARIZADO INCLUYE CONSULTA"
    # (rubro '10' -normalmente confirmado como GastoImagenes, pero para
    # ESTE servicio especifico ya se habia confirmado por rechazo real que
    # esa clasificacion no era correcta -ver el historial de
    # F00500004682-). Resuelto con el catalogo oficial CPMS (SETIIPRES,
    # 21/01/2025): TODOS los codigos de polisomnografia/estudio de sueno
    # (95782, 95783, 95800, 95801, 95805, 95806, 95807, 95808, 95810,
    # 95811) caen bajo Grupo 1 "Servicios medicos y estomatologicos",
    # Seccion 1.6 "Medicina", Subseccion "Neurologia y Procedimientos
    # Neuromusculares" -es un procedimiento medico, NO una categoria de
    # imagenes (no hay ninguna variante de polisomnografia bajo una
    # subseccion de Radiologia/Imagenes en el catalogo)-, asi que va a
    # GastoHonorarios.
    'polisomnografia - estudio de sueno computarizado incluye consulta': 'GastoHonorarios',

    # "CURACION" (rubro '03' -normalmente confirmado como GastoHoteleria,
    # "Hoteleria, Servicio Clinico y Topico"-, pero para ESTE servicio
    # puntual en CENTRO MEDICO MONTE CARMELO se confirmo con un rechazo
    # real que va a GastoHonorarios en cambio). Distinto de "USO DE
    # TOPICO" y "PAQUETE, EQUIPO DE CURACION" (tambien rubro '03', que SI
    # se quedan en Hoteleria sin problema -confirmado en muchos lotes
    # anteriores-): "CURACION" es la unica excepcion. Evidencia: en la
    # prestacion F00500004735 (lote 1000797), el barrido proactivo de una
    # version anterior de esta herramienta reclasifico Curacion de
    # Honorarios (85.00=Cirugia+Curacion) a Hoteleria (97.90=Topico+
    # Paquete+Curacion), y esa version SI fue rechazada por el TEDEF real
    # (coError 2101/2103) -la version original (sin tocar) es la correcta.
    'curacion': 'GastoHonorarios',

    # "DOPPLER" (rubro '10' -normalmente confirmado como GastoImagenes-)
    # confirmado por el usuario como un doppler VASCULAR/HEPATICO
    # (evaluacion clinica de flujo sanguineo), no parte del estudio de
    # imagen por ultrasonido. Coincide con el catalogo CPMS (SETIIPRES):
    # la mayoria de los codigos de "Ecografia doppler (duplex)" no
    # fetales (vascular, hepatico-portal, renal, etc.) caen bajo Grupo 1
    # "Servicios medicos", Seccion 1.6 "Medicina", Subseccion "Estudios
    # Diagnosticos Vasculares no invasivos" -NO bajo la Seccion 1.4
    # "Radiologia/Ultrasonido Diagnostico" donde si cae, por ejemplo,
    # "ECOGRAFIA DE ABDOMEN COMPLETA" (codigo CPMS 76700, confirmado
    # Imagenes sin ambiguedad). Por eso "DOPPLER" va a GastoHonorarios
    # mientras que la ecografia de abdomen en la misma prestacion se
    # queda en GastoImagenes.
    'doppler': 'GastoHonorarios',

    # "OCT (TOMOGRAFIA DE COHERENCIA OPTICA AMBOS OJOS).INCLUYE EQUIPO"
    # (rubro '15') -> GastoImagenes. El CPMS lo clasifica bajo "Seccion
    # Medicina / Oftalmologia" (igual que Doppler), pero a diferencia de
    # este, el error real del TEDEF confirma directamente que el campo
    # Imagenes de esta prestacion debe tener un valor distinto de cero
    # (coError 2105) y el OCT es el unico candidato posible (la
    # consulta ya esta sola en Honorarios). Tiene sentido: el OCT
    # literalmente produce "imagenes computarizadas diagnosticas" (asi
    # lo describe el propio CPMS), a diferencia de un doppler vascular
    # que es una evaluacion clinica de flujo. La seccion CPMS agrupa por
    # especialidad que factura el estudio, no por si genera o no una
    # imagen -son dos clasificaciones distintas.
    'oct (tomografia de coherencia optica ambos ojos).incluye equipo': 'GastoImagenes',

    # "PAPANICOLAU" (rubro '10' -normalmente confirmado como
    # GastoImagenes-) -> GastoLab. Confirmado por catalogo CPMS
    # (SETIIPRES): "Toma de muestra de Papanicolau" (codigo 88150.01)
    # cae bajo Grupo 1 "Servicios medicos", Seccion 1.5 "Patologia y
    # Laboratorio", Subseccion "Citopatologia" -es una prueba de
    # laboratorio (citologia), no un estudio de imagen.
    'papanicolau': 'GastoLab',

    # "EXTIRP.DE LESION LOCAL DE PIEL O GLAND. DE PIEL, CICATRIZAL,
    # INFLAMATO..." (rubro '15') es un procedimiento dermatologico/
    # quirurgico menor (extirpacion de lesion cutanea), mismo patron que
    # "ABLACION DE UNA VERRUGA" y "CRIOTERAPIA" -> GastoHonorarios.
    # Confirmado matematicamente: sumando este monto (90.10) al resto de
    # gastos ya declarados de la prestacion F00500004845 se llega
    # practicamente exacto (247.60 vs 247.61 requerido por Base
    # Imponible, 0.01 de redondeo normal).
    'extirp.de lesion local de piel o gland. de piel, cicatrizal, inflamato': 'GastoHonorarios',

    # "DESTRUC.DE LESION DE PIEL-VERRUGA,NEVUS,QUERATOSIS,ETC.POR
    # ELECTROCOAG" (rubro '15'): mismo patron que Extirpacion/Ablacion -
    # es la EXCISION/destruccion de la lesion en si, un procedimiento
    # dermatologico/quirurgico -> GastoHonorarios.
    'destruc.de lesion de piel-verruga,nevus,queratosis,etc.por electrocoag': 'GastoHonorarios',

    # "ELECTROCAUTERIO .POR VEZ." (rubro '15') -A DIFERENCIA de
    # Extirpacion/Destruccion de lesion (que SI son procedimientos ->
    # Honorarios), el electrocauterio POR SI SOLO (el uso del
    # instrumento, "por vez") va a GastoHoteleria/Servicio Clinico.
    # Confirmado con RECHAZO REAL DOBLE: se intento primero (via
    # evidencia de bloque del lote) meterlo junto con Extirpacion/
    # Destruccion en Honorarios (Honorarios=205.60 = 90.10+115.50), y el
    # TEDEF real rechazo esa clasificacion en DOS prestaciones distintas
    # del mismo lote (F00500004845 y F00500004846) con coError 2101/2103.
    # El valor original (antes de cualquier correccion) ya tenia
    # Electrocauterio dentro de Hoteleria (157.50 = 42.00 Topico + 115.50
    # Electrocauterio), consistente con este resultado.
    'electrocauterio .por vez.': 'GastoHoteleria',
}


def _resolucion_individual(descripcion):
    return SERVICIOS_AMBIGUOS_RESUELTOS.get(_norm(descripcion))


def calcular_suma_real(numdoc, rubros, incluir_t4, dser_lines, dfar_lines, exento_flag='A', campo_nombre=None):
    """rubros=None significa 'cualquier rubro' (se usa para GastoExoneradoIGV,
    que suma TODOS los grupos contables, no uno especifico).

    Si una linea de Tabla 3 tiene un rubro AMBIGUO pero su servicio
    especifico ya tiene una resolucion individual confirmada (ver
    SERVICIOS_AMBIGUOS_RESUELTOS), esa resolucion manda: solo cuenta para
    el campo al que fue resuelta (via campo_nombre), sin importar si su
    rubro esta en `rubros`. Si no tiene resolucion individual, se comporta
    como siempre (solo cuenta si su rubro esta explicitamente en `rubros`).
    """
    total = 0.0
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        linea = dser_lines[i]
        rubro = get_field(linea, S.DSER, 'CodRubro').strip()
        exento = get_field(linea, S.DSER, 'ServicioExento').strip()
        if exento != exento_flag:
            continue

        # las resoluciones individuales (SERVICIOS_AMBIGUOS_RESUELTOS)
        # aplican sin importar si el rubro de la linea es "ambiguo" o
        # "confirmado" -algunos servicios (p.ej. Polisomnografia, rubro
        # '10', normalmente confirmado como Imagenes) tienen una
        # clasificacion individual override porque ya se confirmo con
        # evidencia real que el mapeo generico del rubro no aplica para
        # ese servicio puntual.
        resolucion = _resolucion_individual(get_field(linea, S.DSER, 'DescripcionServicio'))
        bloqueado = _servicio_bloqueado(get_field(linea, S.DSER, 'DescripcionServicio'))
        if bloqueado is not None:
            coincide = False  # nunca cuenta para ningun campo mientras este bloqueado
        elif resolucion is not None:
            coincide = (resolucion == campo_nombre)
        else:
            coincide = (rubros is None or rubro in rubros)

        if coincide:
            presentado = num(get_field(linea, S.DSER, 'MontoPresentado'))
            no_cubierto = num(get_field(linea, S.DSER, 'MontoNoCubierto'))
            total += presentado - no_cubierto

    if incluir_t4:
        for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
            linea = dfar_lines[i]
            exento = get_field(linea, S.DFAR, 'ProductoExento').strip()
            if exento == exento_flag:
                presentado = num(get_field(linea, S.DFAR, 'MontoPresentado'))
                no_cubierto = num(get_field(linea, S.DFAR, 'MontoNoCubierto'))
                total += presentado - no_cubierto

    return round(total, 2)


def advertir_si_rompe_tolerancia(numdoc, lines, spec, idx, campo_cantidad, pendientes, contexto):
    """Cada vez que se ajusta un Monto Presentado de Tabla 3/4 para
    reconciliar con DFAC (Base Imponible o Monto Exonerado de IGV), ese
    ajuste puede alejar el monto de Cantidad x Monto Unitario mas alla de
    la tolerancia +/-0.25 (coError 4030/4105) - la norma que rige ESE
    campo especificamente. Cuando pasa, se advierte de inmediato en el
    reporte en vez de esperar a que aparezca como un error nuevo recien en
    la siguiente validacion de la IAFAS (fue exactamente lo que paso la
    primera vez que se encontro este patron: se reconcilio DFAC, y en la
    ronda siguiente aparecio un 4030/4105 que se pudo haber anticipado)."""
    if pendientes is None:
        return
    cantidad = num(get_field(lines[idx], spec, campo_cantidad))
    unitario = num(get_field(lines[idx], spec, 'MontoUnitario'))
    monto = num(get_field(lines[idx], spec, 'MontoPresentado'))
    esperado = round(cantidad * unitario, 2)
    desviacion = round(monto - esperado, 2)
    if abs(desviacion) <= 0.25:
        return
    pendientes.append({
        'numdoc': numdoc,
        'codigo_invalido': '(alerta preventiva: tolerancia Cantidad x Precio, coError 4030/4105)',
        'candidatos': (
            f"{contexto}: al reconciliar con DFAC, el Monto Presentado quedo en {monto:.2f}, que se desvia "
            f"{desviacion:+.2f} de Cantidad x Monto Unitario ({cantidad:g} x {unitario:.2f} = {esperado:.2f}) "
            f"- fuera del margen +/-0.25 que exige la norma sobre ese campo. Es muy probable que la proxima "
            f"validacion de la IAFAS marque coError 4030/4105 sobre esta misma linea. Revisar antes de "
            f"reenviar: no hay forma de que ambas reglas (tolerancia de precio y totales fijos de DFAC) "
            f"queden satisfechas a la vez sin modificar DFAC."
        ),
    })


def suma_total_real(numdoc, dser_lines, dfar_lines):
    """Suma de TODO lo cubierto en Tabla 3 + Tabla 4 de la prestacion
    (Monto Presentado - Monto No Cubierto de cada linea), sin importar el
    rubro ni si es afecto/exonerado. Es el valor que SIEMPRE debe tener
    Total de Gastos Cubiertos (campo 48): la clasificacion por rubro puede
    discutirse, pero el total no -una reclasificacion solo puede MOVER
    dinero entre campos, nunca crearlo ni perderlo."""
    total = 0.0
    for i in lines_for_numdoc(dser_lines, S.DSER, numdoc):
        total += num(get_field(dser_lines[i], S.DSER, 'MontoPresentado')) - \
                 num(get_field(dser_lines[i], S.DSER, 'MontoNoCubierto'))
    for i in lines_for_numdoc(dfar_lines, S.DFAR, numdoc):
        total += num(get_field(dfar_lines[i], S.DFAR, 'MontoPresentado')) - \
                 num(get_field(dfar_lines[i], S.DFAR, 'MontoNoCubierto'))
    return round(total, 2)


def prestacion_cuadrada(numdoc, date_lines, dser_lines, dfar_lines):
    """True si la prestacion ya es consistente a nivel agregado: la suma de
    los 9 campos 'Gasto por...' es igual al Total de Gastos Cubiertos, y
    ese Total es igual a la suma real de Tabla 3 + Tabla 4. En ese caso la
    clasificacion por campo que hizo la IPRESS se respeta (el validador ya
    la acepto si no vino en el Excel de errores)."""
    i2 = find_single_record(date_lines, S.DATE, numdoc)
    if i2 is None:
        return True
    campos = [c for c, _, _, _ in CAMPOS_GASTO_A_RECALCULAR]
    suma9 = round(sum(num(get_field(date_lines[i2], S.DATE, c)) for c in campos), 2)
    total = num(get_field(date_lines[i2], S.DATE, 'TotalGastosCubiertos'))
    real = suma_total_real(numdoc, dser_lines, dfar_lines)
    return abs(suma9 - total) < 0.005 and abs(total - real) < 0.005


def recalcular_gastos_prestacion(numdoc, date_lines, dser_lines, dfar_lines, solo_si_descuadrado=False,
                                 solo_campos=None):
    """Envoltorio seguro de _recalcular_gastos_prestacion_sin_guardas.

    - solo_si_descuadrado=True (barrido proactivo): si la prestacion ya
      esta cuadrada a nivel agregado (ver prestacion_cuadrada) NO se toca.
      Motivo (bug real, lote 1000834, F00500004995): el barrido movio la
      BIOPSIA (rubro 10) a GastoImagenes aunque la IPRESS ya la tenia
      dentro de GastoHonorarios (aceptado por el validador), y como
      Honorarios estaba bloqueado por un rubro 15, el monto quedo contado
      DOS veces (Total 402.63 -> 474.98) y se genero un error 1107 nuevo.
    - solo_campos (set de nombres de campo): recalcula SOLO esos campos
      (+ el Total como suma exacta). Se usa cuando un modulo solo movio
      centimos en UNA linea: no hay motivo para reclasificar el resto de
      la prestacion. Bug real (lote 1000837, F00500005017): para corregir
      1 centimo de farmacia, el recalculo completo movio S/ 508.80
      (Prueba de Esfuerzo + Ecocardiograma, rubro 10) de Honorarios a
      Imagenes, una clasificacion que el validador ya habia aceptado.
    - SIEMPRE: si el recalculo aleja el Total de Gastos Cubiertos de la
      suma real de Tabla 3/4 (es decir, crea o pierde dinero), se
      DESHACE por completo y no se aplica ningun cambio.
    """
    i2 = find_single_record(date_lines, S.DATE, numdoc)
    if i2 is None:
        return [], 0.0
    if solo_si_descuadrado and prestacion_cuadrada(numdoc, date_lines, dser_lines, dfar_lines):
        return [], 0.0

    linea_original = date_lines[i2]
    real = suma_total_real(numdoc, dser_lines, dfar_lines)
    total_antes = num(get_field(linea_original, S.DATE, 'TotalGastosCubiertos'))

    cambios, delta_total = _recalcular_gastos_prestacion_sin_guardas(numdoc, date_lines, dser_lines, dfar_lines,
                                                                     solo_campos=solo_campos)
    if not cambios:
        return cambios, delta_total

    total_despues = num(get_field(date_lines[i2], S.DATE, 'TotalGastosCubiertos'))
    if abs(total_despues - real) > abs(total_antes - real) + 0.004:
        date_lines[i2] = linea_original  # deshacer: habria doble conteo o perdida
        return [], 0.0
    return cambios, delta_total


def _recalcular_gastos_prestacion_sin_guardas(numdoc, date_lines, dser_lines, dfar_lines, solo_campos=None):
    """Recalcula los campos "Gasto por..." de Tabla 2 (incluido
    GastoExoneradoIGV) de una prestacion, comparando cada uno contra la
    suma real de Tabla 3/4, y despues actualiza Total de Gastos Cubiertos
    (campo 48) como la suma EXACTA de los 9 campos 35-43 -no incrementado
    por delta-, para que quede correcto (coError 2088) incluso si ya
    estaba mal desde antes de este recalculo por una causa no relacionada.

    Si la prestacion tiene alguna linea de Tabla 3 con un CodRubro
    AMBIGUO (ver RUBROS_AMBIGUOS), primero se intenta resolverlo con
    evidencia de OTRAS prestaciones del mismo lote (ver
    resolver_ambiguos_por_lote): si el propio establecimiento ya clasifico
    ese rubro de forma consistente en otra parte del lote, se usa esa
    misma clasificacion aqui. Solo si NO hay evidencia utilizable (o hay
    evidencia contradictoria dentro del mismo lote) se dejan sin tocar los
    campos que ese rubro podria afectar (ver CAMPOS_AMBIGUOS_POR_RUBRO). El
    resto de campos (Farmacia, Laboratorio, etc., que no dependen de esta
    ambiguedad) se recalculan con normalidad, y sus valores actuales
    (tocados o no) SI entran en la suma de Total.

    Devuelve (cambios, delta_total) donde cambios es una lista de
    (campo, valor_antes, valor_despues) - incluye Total de Gastos
    Cubiertos si tambien cambio.
    """
    i2 = find_single_record(date_lines, S.DATE, numdoc)
    if i2 is None:
        return [], 0.0

    resueltos = resolver_ambiguos_para_prestacion(numdoc, date_lines, dser_lines, dfar_lines)
    no_tocar = campos_a_no_tocar(numdoc, dser_lines, resueltos)

    cambios = []
    for campo, rubros, incluir_t4, exento_flag in CAMPOS_GASTO_A_RECALCULAR:
        if solo_campos is not None and campo not in solo_campos:
            continue
        # si algun rubro ambiguo de esta prestacion se resolvio (con
        # evidencia del lote) hacia ESTE campo especifico, se suma tambien
        # -asi el rubro '15' resuelto a GastoHonorarios en este lote entra
        # en su calculo, igual que cualquier otro rubro confirmado.
        rubros_extra = {r for r, c in resueltos.items() if c == campo}
        rubros_efectivos = None if rubros is None else (rubros | rubros_extra)
        correcto = calcular_suma_real(numdoc, rubros_efectivos, incluir_t4, dser_lines, dfar_lines,
                                       exento_flag, campo_nombre=campo)
        actual = num(get_field(date_lines[i2], S.DATE, campo))

        if campo in no_tocar:
            # el campo esta bloqueado (por ambiguedad sin resolver EN
            # ALGUNA de sus lineas), pero eso no debe impedir sumar un
            # item de la MISMA prestacion que SI tiene resolucion
            # individual confirmada (ver SERVICIOS_AMBIGUOS_RESUELTOS).
            # Lo que si se protege es una DISMINUCION: si el valor
            # "correcto" calculado (que excluye por diseño cualquier item
            # todavia sin resolver) sale MENOR que el actual declarado,
            # aplicarlo perderia silenciosamente el aporte de ese item sin
            # resolver -eso es exactamente lo que se quiere evitar. Solo
            # se aplica cuando el nuevo valor es mayor o igual (agregar,
            # nunca quitar, mientras siga bloqueado).
            if correcto <= actual + 0.004:
                continue

        if abs(correcto - actual) < 0.005:
            continue
        date_lines[i2] = set_field(date_lines[i2], S.DATE, campo, money(correcto))
        cambios.append((campo, actual, correcto))

    # Total de Gastos Cubiertos = suma EXACTA de los 9 campos de gasto
    # (35 a 43) vigentes AHORA (ya con los ajustes de arriba aplicados,
    # incluidos los campos que no se tocaron por ambiguedad -su valor
    # actual sigue siendo valido para la suma, solo no se reclasifico).
    campos_35_a_43 = [campo for campo, _, _, _ in CAMPOS_GASTO_A_RECALCULAR]
    suma_9_campos = round(sum(num(get_field(date_lines[i2], S.DATE, c)) for c in campos_35_a_43), 2)
    total_actual = num(get_field(date_lines[i2], S.DATE, 'TotalGastosCubiertos'))
    if abs(suma_9_campos - total_actual) >= 0.005:
        date_lines[i2] = set_field(date_lines[i2], S.DATE, 'TotalGastosCubiertos', money(suma_9_campos))
        cambios.append(('TotalGastosCubiertos', total_actual, suma_9_campos))

    delta_total = round(suma_9_campos - total_actual, 2)
    return cambios, delta_total


def campo_de_servicio(linea):
    """Campo de Tabla 2 al que pertenece una linea de Tabla 3 segun las
    reglas de la herramienta (exonerado, resolucion individual, rubro).
    None si no se puede determinar con certeza (rubro ambiguo, vacio...)."""
    if get_field(linea, S.DSER, 'ServicioExento').strip() == 'D':
        return 'GastoExoneradoIGV'
    desc = get_field(linea, S.DSER, 'DescripcionServicio')
    if _servicio_bloqueado(desc) is not None:
        return None
    res = _resolucion_individual(desc)
    if res is not None:
        return res
    rubro = get_field(linea, S.DSER, 'CodRubro').strip()
    if rubro in RUBROS_AMBIGUOS:
        return None
    for campo, rubros, _t4, flag in CAMPOS_GASTO_A_RECALCULAR:
        if rubros is not None and flag == 'A' and rubro in rubros:
            return campo
    return None


def campo_consistente(numdoc, campo, date_lines, dser_lines, dfar_lines):
    """True si el valor declarado de ese campo en Tabla 2 coincide HOY con
    la suma real que calcula la herramienta -es decir, la IPRESS clasifica
    ese campo igual que la herramienta, y recalcularlo no reclasifica nada."""
    i2 = find_single_record(date_lines, S.DATE, numdoc)
    datos = _campo_por_nombre(campo)
    if i2 is None or datos is None:
        return False
    _, rubros, incluir_t4, flag = datos
    # un rubro ambiguo resuelto (por el lote o por la propia prestacion)
    # hacia este campo cuenta como parte de su suma real
    resueltos = resolver_ambiguos_para_prestacion(numdoc, date_lines, dser_lines, dfar_lines)
    extra = {r for r, c in resueltos.items() if c == campo}
    if rubros is not None and extra:
        rubros = rubros | extra
    real = calcular_suma_real(numdoc, rubros, incluir_t4, dser_lines, dfar_lines, flag, campo_nombre=campo)
    return abs(num(get_field(date_lines[i2], S.DATE, campo)) - real) < 0.005
