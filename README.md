# Corrector TEDEF (versión Vercel, todo en el navegador)

Página web para corregir las tramas TEDEF que observa la IAFAS. Se sube el
**ZIP del lote** y el **Excel de errores**, y en la misma página se ven el
resumen, los avisos y los cambios, y se descarga el **ZIP corregido listo para
TEDEF**.

**Todo se procesa dentro del navegador** de quien abre la página: el corrector
(Python) corre en WebAssembly con [Pyodide](https://pyodide.org). Vercel solo
entrega la página; las tramas y los datos de pacientes **nunca se suben a
ningún servidor**.

## Publicar en Vercel

1. Sube esta carpeta a un repositorio de GitHub (los archivos tal cual; no
   subas `node_modules`).
2. En vercel.com: **Add New → Project → Import** ese repositorio.
3. Vercel lee `vercel.json` y ya queda configurado:
   - Install: `npm install`
   - Build: `npm run build`
   - Output: `public`
   - Framework: *Other*
4. **Deploy**. No hace falta configurar variables de entorno ni base de datos.

También se puede desde la consola: `npx vercel --prod` dentro de la carpeta.

## Probarlo en tu computadora

```bash
npm install
npm start
```

Abrir **http://localhost:3000**.

## Dónde se guarda cada cosa

- **Historial de lotes**: en el navegador (IndexedDB), solo en esa computadora
  y en ese navegador. Se guardan los últimos 40 lotes con sus archivos para
  volver a descargarlos. Cada lote se puede borrar con *Borrar este lote del
  historial*. En modo incógnito no se guarda.
- **Carpeta en la computadora (Chrome y Edge)**: cada lote final se guarda en
  `Lote NNNNNNN` con las tramas sueltas. El navegador puede pedir permiso de nuevo
  después de cerrarlo.
- Las descargas normales van a la carpeta de Descargas.

## Cómo se usa

1. Arrastra el ZIP y el Excel de errores, y pulsa **Corregir lote**.
2. Si el lote tiene facturas con **medicamento o procedimiento observado**, aparecen
   en "Avisos de código" con una casilla. Marca las que quieres sacar del lote
   (vienen todas marcadas) y pulsa **Retirar facturas y generar lote final**. El
   resto se corrige y queda **Listo para enviar a TEDEF**. Las facturas retiradas
   quedan listadas (y en el reporte) para pedir el código a TEDEF y reenviarlas aparte.
   Los errores de **CIE10** no se retiran: se corrigen en el sistema de la clínica.
3. **Guardar carpeta para TEDEF** (Chrome / Edge): la primera vez eliges una
   carpeta de tu computadora; el sistema crea dentro `Lote NNNNNNN` con las
   tramas **sueltas (.txt), sin ZIP**. El reporte en Excel queda al lado, fuera de
   esa carpeta. En TEDEF abres la carpeta, **Ctrl + A** y subes. Cuando el lote ya
   es final y la carpeta está elegida, se guarda sola.
4. En "Otras descargas" siguen el ZIP, las tramas una por una y la selección.

### Volver a subir un lote corregido

Cuando un lote sale con **avisos** (o con problemas), aparece **Volver a subir
lote corregido**. Se sube el **ZIP corregido** y el **Excel de errores** de ese
mismo lote, y el sistema dice:

- **PASA**: lo observado quedó resuelto y el lote cuadra.
- **NO PASA**: con el detalle aviso por aviso (*Sigue igual*, *Código nuevo
  inválido*, facturas que no cuadran, o si el ZIP es de otro lote).

Cada aviso del envío anterior sale como *Resuelto*, *Código cambiado* (TEDEF
validará el código nuevo), *Fuera del lote* o *Sigue igual*. Los reenvíos
aparecen en el historial debajo del lote original.

## Estructura

```
public/index.html, styles.css, app.js   la página
public/motor.js                         Web Worker que corre el corrector Python
python/tedef_lib/                       el corrector TEDEF (misma lógica que la versión de escritorio)
python/web_api.py                       arma el resumen y los archivos para la página
python/vendor/                          openpyxl y et_xmlfile (leer/escribir Excel)
scripts/build.js                        copia Pyodide a public/ y empaqueta python/ en public/corrector.zip
scripts/servir.js                       servidor local para npm start
```

Para cambiar una regla de corrección se edita `python/tedef_lib/` y se vuelve a
publicar (Vercel corre `npm run build` solo).


## Opciones y reglas añadidas (nov 2026)

- **Opción "cantidad 1 × monto"** (casilla en la pantalla de subida, apagada por defecto): cuando una multiplicación
  Cantidad × Precio queda fuera de ±0.25 y el monto no se puede mover (DFAC es fijo), deja Cantidad = 1 y
  Precio = Monto. Pierde la cantidad real; queda anotada en `REPORTE_correcciones.xlsx`. Código: `python/tedef_lib/fix_cantidad_uno.py`.
- **Rubro 15 ambiguo resuelto con la propia factura**: si la Tabla 2 de esa prestación ya declara el rubro dentro de un
  campo con suma exacta, el ajuste de Base Imponible puede usar servicios de ese campo (antes quedaba bloqueado).
