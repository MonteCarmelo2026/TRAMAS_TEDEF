// Motor de corrección: corre en un Web Worker DENTRO DEL NAVEGADOR.
// Carga Python (Pyodide) desde este mismo sitio y el corrector TEDEF
// (corrector.zip). Las tramas nunca salen de la computadora.
/* global loadPyodide */
importScripts('motor-config.js');
importScripts('pyodide/pyodide.js');

let py = null;

const listo = (async () => {
  const base = new URL('./', self.location.href).href;
  py = await loadPyodide({ indexURL: base + 'pyodide/' });
  const r = await fetch(base + 'corrector.zip?v=' + self.CORRECTOR_VERSION);
  if (!r.ok) throw new Error('No se pudo descargar el corrector (corrector.zip).');
  py.unpackArchive(await r.arrayBuffer(), 'zip', { extractDir: '/app' });
  py.runPython(`
import sys, warnings
sys.path.insert(0, '/app/vendor')
sys.path.insert(0, '/app')
sys.dont_write_bytecode = True
warnings.filterwarnings('ignore')
import web_api
`);
  self.postMessage({ tipo: 'listo', version: self.CORRECTOR_VERSION });
})().catch((e) => {
  self.postMessage({ tipo: 'fallo', error: String(e && e.message ? e.message : e) });
  throw e;
});

function borrar(dir) {
  try {
    for (const n of py.FS.readdir(dir)) {
      if (n === '.' || n === '..') continue;
      const p = dir + '/' + n;
      if (py.FS.isDir(py.FS.stat(p).mode)) borrar(p); else py.FS.unlink(p);
    }
    py.FS.rmdir(dir);
  } catch (_) { /* nada */ }
}

self.onmessage = async (e) => {
  const job = e.data;
  try { await listo; } catch (err) { self.postMessage({ tipo: 'error', id: job.id, error: 'El motor no pudo iniciar.' }); return; }
  const dir = '/trabajo/' + job.id;
  try {
    py.FS.mkdirTree(dir + '/out');
    py.FS.writeFile(dir + '/lote.zip', new Uint8Array(job.zip));
    py.FS.writeFile(dir + '/errores.xlsx', new Uint8Array(job.excel));
    const procesar = py.globals.get('web_api').procesar;
    const json = procesar(dir + '/lote.zip', dir + '/errores.xlsx', dir + '/out', 'avisar', job.zipNombre, job.previo || null, job.retirar || null, !!job.cantidadUno);
    procesar.destroy();
    const archivos = {};
    const transfer = [];
    for (const n of py.FS.readdir(dir + '/out')) {
      if (n === '.' || n === '..') continue;
      const datos = py.FS.readFile(dir + '/out/' + n);
      archivos[n] = datos;
      transfer.push(datos.buffer);
    }
    self.postMessage({ tipo: 'resultado', id: job.id, resumen: JSON.parse(json), archivos }, transfer);
  } catch (err) {
    const msg = String(err && err.message ? err.message : err);
    const lineas = msg.trim().split('\n').filter(Boolean);
    self.postMessage({ tipo: 'error', id: job.id, error: lineas[lineas.length - 1] || msg, detalle: msg });
  } finally {
    borrar(dir);
  }
};
