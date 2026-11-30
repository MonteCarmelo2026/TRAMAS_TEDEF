'use strict';
// Corrector TEDEF: todo corre en este navegador.
//  - motor.js (Web Worker) ejecuta el corrector Python con Pyodide.
//  - El historial se guarda en IndexedDB (solo en esta computadora).
//  - Opcional: cada lote corregido se guarda en una carpeta elegida por el usuario.
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const MAX_LOTES = 40;
  const estado = { zip: null, excel: null, actual: null, registro: null, motorListo: false, urls: [] };

  // ---------- formato ----------
  const factura = (nd) => {
    const m = /^([A-Z]\w{3})(\d{8})$/.exec(nd || '');
    return m ? `${m[1]}-${m[2]}` : (nd || '—');
  };
  const periodo = (p) => (/^\d{6}$/.test(p || '') ? `${p.slice(0, 4)}-${p.slice(4)}` : p || '');
  const tam = (b) => (b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1048576).toFixed(1)} MB`);
  const campoCorto = (c) => String(c || '').replace(/^\s*\d+\s*\|\s*/, '');
  const CATEG = {
    corregido: 'Corregido', aviso: 'Aviso', retirada: 'Fuera del lote', sin_cambio: 'Sin cambio',
    revisar: 'Revisar', no_reconocido: 'No reconocido',
  };
  const tipoAviso = (t) => (/MEDICAMENTO/.test(t) ? 'Código de medicamento (GTIN) observado'
    : /PROCEDIMIENTO/.test(t) ? 'Código de procedimiento observado'
      : /CIE10/.test(t) ? 'Diagnóstico CIE10 observado' : t);
  const limpiarTipo = (t) => String(t || '').replace(/^\(|\)$/g, '').replace(/^CONFLICTO: /, 'Conflicto: ')
    .replace(/^verificacion final - residual tras \d+ pasadas$/, 'Verificación final').replace(/^alerta preventiva: /, 'Alerta: ');
  const fechaHora = (t) => new Date(t).toLocaleString('es-PE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  const nuevoId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;

  // ---------- motor (Web Worker) ----------
  const espera = new Map();
  let motor;
  let vigilante = null;
  function rechazarPendientes(msg) {
    for (const [, p] of espera) p.mal(new Error(msg));
    espera.clear();
  }
  function iniciarMotor() {
    estado.motorListo = false;
    pintarMotor('cargando', 'Cargando motor…');
    clearTimeout(vigilante);
    // si en 45 s no está listo, se avisa en vez de quedarse mudo
    vigilante = setTimeout(() => {
      if (estado.motorListo) return;
      pintarMotor('error', 'Motor lento · tocar para reintentar');
      mensaje('#mensaje-subir', 'El motor está tardando más de lo normal en cargar (revisa la conexión a internet). Toca el aviso de arriba a la derecha para reintentar o recarga la página con Ctrl + F5.', true);
    }, 45000);
    try { motor = new Worker('motor.js'); } catch (err) {
      pintarMotor('error', 'No se pudo iniciar el motor');
      mensaje('#mensaje-subir', `Este navegador no pudo iniciar el motor (${err.message}). Usa Chrome o Edge actualizados.`, true);
      return;
    }
    motor.onmessage = (e) => {
      const m = e.data;
      if (m.tipo === 'listo') {
        clearTimeout(vigilante);
        estado.motorListo = true; pintarMotor('listo', 'Listo para corregir');
        if (/^(El motor|No se pudo cargar el motor)/.test($('#mensaje-subir').textContent)) mensaje('#mensaje-subir', '');
        actualizarBotones(); return;
      }
      if (m.tipo === 'fallo') {
        clearTimeout(vigilante);
        pintarMotor('error', 'Motor falló · tocar para reintentar');
        mensaje('#mensaje-subir', `No se pudo cargar el motor: ${m.error}. Toca el aviso de arriba a la derecha para reintentar o recarga con Ctrl + F5.`, true);
        return;
      }
      const p = espera.get(m.id);
      if (!p) return;
      espera.delete(m.id);
      if (m.tipo === 'resultado') p.ok(m); else p.mal(new Error(m.error || 'Error al procesar el lote.'));
    };
    const caida = (e) => {
      console.error(e);
      clearTimeout(vigilante);
      estado.motorListo = false;
      pintarMotor('error', 'Motor detenido · tocar para reintentar');
      rechazarPendientes('El motor se detuvo (puede ser falta de memoria en esta computadora). Cierra otras pestañas, toca "Motor detenido" arriba para reiniciarlo y vuelve a corregir.');
      actualizarBotones();
    };
    motor.onerror = caida;
    motor.onmessageerror = caida;
  }
  function reiniciarMotor() {
    try { motor && motor.terminate(); } catch (_) { /* nada */ }
    rechazarPendientes('Se canceló la corrección.');
    iniciarMotor();
  }
  $('#motor-estado').addEventListener('click', () => { if ($('#motor-estado').dataset.estado === 'error') reiniciarMotor(); });
  $('#motor-estado').addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && $('#motor-estado').dataset.estado === 'error') { e.preventDefault(); reiniciarMotor(); } });
  function pintarMotor(est, txt) {
    const el = $('#motor-estado');
    el.dataset.estado = est; el.lastElementChild.textContent = txt;
    el.tabIndex = est === 'error' ? 0 : -1;
    el.setAttribute('role', est === 'error' ? 'button' : 'status');
  }
  async function procesar(zipFile, excelFile, previo, retirar) {
    const id = nuevoId();
    const [zip, excel] = await Promise.all([zipFile.arrayBuffer(), excelFile.arrayBuffer()]);
    return new Promise((ok, mal) => {
      espera.set(id, { ok, mal });
      motor.postMessage({ id, zip, excel, zipNombre: zipFile.name, previo: previo ? JSON.stringify(previo) : null, retirar: retirar && retirar.length ? JSON.stringify(retirar) : null, cantidadUno: !!($('#opt-cantidad-uno') && $('#opt-cantidad-uno').checked) }, [zip, excel]);
    });
  }

  try {
    const optCU = $('#opt-cantidad-uno');
    if (optCU) {
      optCU.checked = localStorage.getItem('tedef-cantidad-uno') === '1';
      optCU.addEventListener('change', () => { try { localStorage.setItem('tedef-cantidad-uno', optCU.checked ? '1' : '0'); } catch (e) {} });
    }
  } catch (e) {}

  // ---------- IndexedDB ----------
  let dbp;
  function db() {
    if (!dbp) {
      dbp = new Promise((ok, mal) => {
        const r = indexedDB.open('corrector-tedef', 1);
        r.onupgradeneeded = () => {
          r.result.createObjectStore('lotes', { keyPath: 'id' });
          r.result.createObjectStore('ajustes');
        };
        r.onsuccess = () => ok(r.result);
        r.onerror = () => mal(r.error);
      });
    }
    return dbp;
  }
  async function tx(store, modo, fn) {
    const d = await db();
    return new Promise((ok, mal) => {
      const t = d.transaction(store, modo);
      const s = t.objectStore(store);
      const r = fn(s);
      t.oncomplete = () => ok(r && 'result' in r ? r.result : undefined);
      t.onerror = () => mal(t.error);
      t.onabort = () => mal(t.error);
    });
  }
  const guardarLote = (reg) => tx('lotes', 'readwrite', (s) => s.put(reg));
  const leerLote = (id) => tx('lotes', 'readonly', (s) => s.get(id));
  const todosLotes = () => tx('lotes', 'readonly', (s) => s.getAll());
  const borrarLote = (id) => tx('lotes', 'readwrite', (s) => s.delete(id));
  const leerAjuste = (k) => tx('ajustes', 'readonly', (s) => s.get(k));
  const guardarAjuste = (k, v) => tx('ajustes', 'readwrite', (s) => s.put(v, k));
  const borrarAjuste = (k) => tx('ajustes', 'readwrite', (s) => s.delete(k));

  async function podarHistorial() {
    const lista = (await todosLotes()).sort((a, b) => b.creado - a.creado);
    for (const l of lista.slice(MAX_LOTES)) await borrarLote(l.id);
  }

  // ---------- vistas ----------
  function mostrar(vista) {
    for (const v of ['subir', 'procesando', 'resultado']) $(`#vista-${v}`).hidden = v !== vista;
    window.scrollTo({ top: 0 });
  }
  function mensaje(sel, txt, error = false) {
    const m = $(sel);
    m.textContent = txt || '';
    m.classList.toggle('error', !!error);
  }

  // ---------- subir ----------
  function clasificar(files, destino, msgSel) {
    const ignorados = [];
    for (const f of files) {
      const n = f.name.toLowerCase();
      if (n.endsWith('.zip')) destino.zip = f;
      else if (n.endsWith('.xlsx') || n.endsWith('.xls')) destino.excel = f;
      else ignorados.push(f.name);
    }
    mensaje(msgSel, ignorados.length ? `No reconozco ${ignorados.join(', ')}. Solo se usan un .zip y un .xlsx.` : '', ignorados.length > 0);
  }
  function pintarRanuras() {
    for (const tipo of ['zip', 'excel']) {
      const f = estado[tipo];
      $(`#ranura-${tipo}`).dataset.vacia = f ? '0' : '1';
      $(`#nombre-${tipo}`).textContent = f ? f.name : 'Falta';
    }
    actualizarBotones();
  }
  function actualizarBotones() {
    $('#btn-corregir').disabled = !(estado.zip && estado.excel);
    $('#btn-verificar').disabled = !(reenv.zip && reenv.excel);
    if (estado.zip && estado.excel && !estado.motorListo) mensaje('#mensaje-subir', 'El motor todavía está cargando… (solo la primera vez tarda unos segundos)');
    else if (estado.motorListo && $('#mensaje-subir').textContent.startsWith('El motor')) mensaje('#mensaje-subir', '');
  }
  function zonaArrastre(zona, alSoltar) {
    ['dragenter', 'dragover'].forEach((ev) => zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.add('encima'); }));
    ['dragleave', 'drop'].forEach((ev) => zona.addEventListener(ev, () => zona.classList.remove('encima')));
    zona.addEventListener('drop', (e) => { e.preventDefault(); alSoltar(e.dataTransfer.files); });
  }
  const asignar = (files) => { clasificar(files, estado, '#mensaje-subir'); pintarRanuras(); };
  zonaArrastre($('#zona'), asignar);
  $('#vista-subir').addEventListener('dragover', (e) => e.preventDefault());
  $('#vista-subir').addEventListener('drop', (e) => { if (e.target.closest('#zona')) return; e.preventDefault(); asignar(e.dataTransfer.files); });
  $('#input-archivos').addEventListener('change', (e) => { asignar(e.target.files); e.target.value = ''; });
  $$('[data-quitar]').forEach((b) => b.addEventListener('click', () => { estado[b.dataset.quitar] = null; pintarRanuras(); }));

  const retirables = (R) => [...new Set((R.avisos || []).filter((x) => x.clave === 'medicamento' || x.clave === 'procedimiento').map((x) => x.factura))];

  async function correr(zipFile, excelFile, previoReg, titulo, retirar) {
    $('#procesando-tit').textContent = titulo;
    $('#procesando-detalle').textContent = zipFile.name;
    $('#btn-cancelar-proceso').hidden = true;
    mostrar('procesando');
    const tardanza = setTimeout(() => { $('#btn-cancelar-proceso').hidden = false; $('#procesando-detalle').textContent = `${zipFile.name} · está tardando más de lo normal; puedes cancelar y reintentar`; }, 20000);
    let m;
    try { m = await procesar(zipFile, excelFile, previoReg ? previoReg.resumen : null, retirar); } finally { clearTimeout(tardanza); }
    const permisoCarpeta = await permisoSilencioso();   // nunca abre avisos del navegador: si no hay permiso, el lote se guarda con el botón
    const reg = {
      id: m.id,
      creado: Date.now(),
      padre: previoReg ? previoReg.id : null,
      entradas: { zip: zipFile.name, excel: excelFile.name },
      originales: { zip: new Blob([await zipFile.arrayBuffer()], { type: 'application/zip' }), excel: new Blob([await excelFile.arrayBuffer()]) },
      resumen: m.resumen,
      archivos: Object.fromEntries(Object.entries(m.archivos).map(([n, d]) => [n, new Blob([d], { type: tipoMime(n) })])),
    };
    // solo se guarda sola en la carpeta cuando el lote ya es final (sin facturas por retirar)
    if (permisoCarpeta && !retirables(m.resumen).length) reg.guardadoEn = await guardarEnCarpeta(reg);
    try { await guardarLote(reg); await podarHistorial(); } catch (err) { console.warn('No se pudo guardar en el historial', err); }
    return reg;
  }
  const tipoMime = (n) => (n.endsWith('.zip') ? 'application/zip' : n.endsWith('.xlsx')
    ? 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' : 'text/plain');

  $('#form-subir').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!(estado.zip && estado.excel)) return;
    if (!estado.motorListo) { mensaje('#mensaje-subir', 'El motor todavía no está listo. Espera a que arriba diga "Listo para corregir"; si dice que falló, tócalo para reintentar.', true); return; }
    try {
      const reg = await correr(estado.zip, estado.excel, null, 'Corrigiendo el lote…');
      estado.zip = null; estado.excel = null; pintarRanuras();
      pintarResultado(reg);
      cargarHistorial();
    } catch (err) {
      mostrar('subir');
      mensaje('#mensaje-subir', err.message, true);
    }
  });

  $('#btn-nuevo').addEventListener('click', () => {
    estado.actual = null; estado.registro = null;
    $$('.h-item').forEach((b) => b.removeAttribute('aria-current'));
    mostrar('subir');
  });

  // ---------- historial ----------
  async function cargarHistorial() {
    let lista = [];
    try { lista = await todosLotes(); } catch {
      $('#historial-nota').textContent = 'Este navegador no permite guardar el historial (¿modo incógnito?). Descarga los archivos antes de cerrar.';
    }
    lista.sort((a, b) => b.creado - a.creado);
    const porId = new Map(lista.map((l) => [l.id, l]));
    const raiz = (l) => { let r = l; const vistos = new Set(); while (r.padre && porId.has(r.padre) && !vistos.has(r.id)) { vistos.add(r.id); r = porId.get(r.padre); } return r.id; };
    const grupos = new Map();
    for (const l of lista) { const k = raiz(l); if (!grupos.has(k)) grupos.set(k, []); grupos.get(k).push(l); }
    const ordenados = [];
    for (const [k, items] of grupos) ordenados.push(porId.get(k), ...items.filter((x) => x.id !== k).sort((a, b) => a.creado - b.creado));
    const ul = $('#historial-lista');
    ul.innerHTML = ordenados.length ? ordenados.map((l) => {
      const R = l.resumen, m = R.meta || {};
      const nAv = (R.avisos || []).length;
      const pill = R.reenvio
        ? (R.reenvio.veredicto === 'pasa' ? ['corregido', 'Pasa'] : ['revisar', 'No pasa'])
        : R.estado === 'listo' ? ['corregido', 'Listo'] : R.estado === 'avisos' ? ['aviso', `${nAv} aviso${nAv === 1 ? '' : 's'}`] : ['revisar', 'Revisar'];
      const hijo = l.padre && porId.has(l.padre);
      const env = m.envio ? ` · envío ${esc(m.envio)}` : '';
      return `<li><button type="button" class="h-item${hijo ? ' h-hijo' : ''}" data-id="${esc(l.id)}"${l.id === estado.actual ? ' aria-current="true"' : ''}>
        <span class="h-lote">${hijo ? '<span class="h-tag">Reenvío</span><br>' : ''}${esc(m.lote || '—')}</span>
        <span class="pill" data-c="${pill[0]}">${esc(pill[1])}</span>
        <span class="h-meta">IAFAS ${esc(m.iafas || '—')}${env} · ${esc(fechaHora(l.creado))}</span>
      </button></li>`;
    }).join('') : '<li class="historial-vacio">Todavía no corriges ningún lote en este navegador.</li>';
  }
  async function abrir(id) {
    const reg = await leerLote(id).catch(() => null);
    if (reg) pintarResultado(reg); else cargarHistorial();
  }
  $('#historial-lista').addEventListener('click', (e) => {
    const b = e.target.closest('.h-item');
    if (b) abrir(b.dataset.id);
  });
  $('#btn-borrar').addEventListener('click', async () => {
    if (!estado.registro) return;
    const reg = estado.registro;
    const hijos = (await todosLotes()).filter((l) => l.padre === reg.id);
    for (const h of hijos) { h.padre = reg.padre; await guardarLote(h); }
    await borrarLote(reg.id);
    estado.actual = null; estado.registro = null;
    await cargarHistorial();
    mostrar('subir');
  });

  // ---------- archivos: URLs, selección, ZIP ----------
  function urlDe(nombre) {
    const b = estado.registro && estado.registro.archivos[nombre];
    if (!b) return '#';
    const u = URL.createObjectURL(b);
    estado.urls.push(u);
    return u;
  }
  function liberarUrls() { estado.urls.forEach((u) => URL.revokeObjectURL(u)); estado.urls = []; }
  function descargar(blob, nombre) {
    const u = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = u; a.download = nombre; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 30000);
  }

  // ZIP sin compresión (las tramas pesan poco), con los nombres tal cual
  const CRC = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
    return t;
  })();
  const crc32 = (b) => { let c = 0xffffffff; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  async function zipSimple(entradas) {
    const enc = new TextEncoder();
    const d = new Date();
    const hora = (d.getHours() << 11) | (d.getMinutes() << 5) | (d.getSeconds() >> 1);
    const fecha = ((d.getFullYear() - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate();
    const partes = [], central = [];
    let off = 0;
    for (const [nombre, blob] of entradas) {
      const datos = new Uint8Array(await blob.arrayBuffer());
      const n = enc.encode(nombre), crc = crc32(datos);
      const loc = new DataView(new ArrayBuffer(30));
      loc.setUint32(0, 0x04034b50, true); loc.setUint16(4, 20, true); loc.setUint16(6, 0x0800, true); loc.setUint16(8, 0, true);
      loc.setUint16(10, hora, true); loc.setUint16(12, fecha, true); loc.setUint32(14, crc, true);
      loc.setUint32(18, datos.length, true); loc.setUint32(22, datos.length, true); loc.setUint16(26, n.length, true);
      partes.push(loc, n, datos);
      const cen = new DataView(new ArrayBuffer(46));
      cen.setUint32(0, 0x02014b50, true); cen.setUint16(4, 20, true); cen.setUint16(6, 20, true); cen.setUint16(8, 0x0800, true);
      cen.setUint16(12, hora, true); cen.setUint16(14, fecha, true); cen.setUint32(16, crc, true);
      cen.setUint32(20, datos.length, true); cen.setUint32(24, datos.length, true); cen.setUint16(28, n.length, true);
      cen.setUint32(42, off, true);
      central.push(cen, n);
      off += 30 + n.length + datos.length;
    }
    const tamC = central.reduce((s, b) => s + b.byteLength, 0);
    const fin = new DataView(new ArrayBuffer(22));
    fin.setUint32(0, 0x06054b50, true); fin.setUint16(8, entradas.length, true); fin.setUint16(10, entradas.length, true);
    fin.setUint32(12, tamC, true); fin.setUint32(16, off, true);
    return new Blob([...partes, ...central, fin], { type: 'application/zip' });
  }

  function actualizarSeleccion() {
    const sel = $$('.sel-trama').filter((c) => c.checked);
    const b = $('#btn-seleccion');
    b.disabled = !sel.length;
    b.textContent = sel.length ? `Descargar ${sel.length} seleccionada${sel.length === 1 ? '' : 's'}` : 'Descargar seleccionadas';
  }
  $('#r-tramas').addEventListener('change', actualizarSeleccion);
  $('#check-todos').addEventListener('change', (e) => { $$('.sel-trama').forEach((c) => { c.checked = e.target.checked; }); actualizarSeleccion(); });
  $('#btn-seleccion').addEventListener('click', async () => {
    const reg = estado.registro;
    const sel = $$('.sel-trama').filter((c) => c.checked).map((c) => c.value);
    if (!reg || !sel.length) return;
    if (sel.length === 1) { descargar(reg.archivos[sel[0]], sel[0]); return; }
    const zip = await zipSimple(sel.map((n) => [n, reg.archivos[n]]));
    descargar(zip, `tramas_seleccionadas_${(reg.resumen.meta || {}).lote || 'lote'}.zip`);
  });

  // arrastrar fuera del navegador (Chrome / Edge: a una carpeta o al escritorio)
  function arrastrar(e, nombre, tipo, href) {
    try { e.dataTransfer.setData('DownloadURL', `${tipo}:${nombre}:${href}`); } catch { /* otro navegador */ }
    e.dataTransfer.setData('text/uri-list', href);
    e.dataTransfer.effectAllowed = 'copy';
  }
  $('#zipcard').addEventListener('dragstart', (e) => arrastrar(e, $('#zip-nombre').textContent, 'application/zip', $('#btn-zip').href));
  $('#r-tramas').addEventListener('dragstart', (e) => {
    const t = e.target.closest('.trama-txt');
    if (t) arrastrar(e, t.dataset.nombre, 'text/plain', t.dataset.href);
  });

  // ---------- carpeta local (File System Access API: Chrome / Edge) ----------
  const soportaCarpeta = 'showDirectoryPicker' in window;
  let carpeta = null;
  async function pintarCarpeta() {
    $('#b-carpeta').hidden = !soportaCarpeta;
    if (!soportaCarpeta) return;
    $('#btn-carpeta').textContent = carpeta ? 'Cambiar carpeta' : 'Elegir carpeta';
    $('#b-guardar').hidden = !soportaCarpeta; $('#sin-carpeta').hidden = soportaCarpeta;
    $('#btn-carpeta-quitar').hidden = !carpeta;
    $('#carpeta-txt').innerHTML = carpeta
      ? `Cada lote final se guarda en <b>${esc(carpeta.name)}</b>, en su propia carpeta con las tramas sueltas.`
      : 'Elige una carpeta de esta computadora: cada lote final se guarda ahí en su propia carpeta con las tramas sueltas.';
  }
  async function permisoSilencioso() {
    if (!carpeta) return false;
    try {
      return await Promise.race([
        carpeta.queryPermission({ mode: 'readwrite' }).then((r) => r === 'granted'),
        new Promise((ok) => setTimeout(() => ok(false), 1500)),
      ]);
    } catch { return false; }
  }
  async function pedirPermisoCarpeta() {
    if (!carpeta) return false;
    try {
      const o = { mode: 'readwrite' };
      if ((await carpeta.queryPermission(o)) === 'granted') return true;
      return (await carpeta.requestPermission(o)) === 'granted';
    } catch { return false; }
  }
  const limpioNombre = (s) => String(s).replace(/[\\/:*?"<>|]+/g, '_').trim();
  async function escribir(dir, nombre, blob) {
    const f = await dir.getFileHandle(nombre, { create: true });
    const w = await f.createWritable();
    await w.write(blob);
    await w.close();
  }
  // Crea  <carpeta elegida>/Lote N/  con las tramas .txt sueltas (sin ZIP),
  // y el reporte AL LADO (fuera de la carpeta del lote, para que Ctrl+A en TEDEF solo tome las tramas)
  async function guardarEnCarpeta(reg) {
    try {
      const m = reg.resumen.meta || {};
      const nombre = limpioNombre(`Lote ${m.lote || 'sin numero'}${m.envio ? ` envio ${m.envio}` : ''}`);
      const dir = await carpeta.getDirectoryHandle(nombre, { create: true });
      for (const t of reg.resumen.archivos.tramas) await escribir(dir, t.nombre, reg.archivos[t.nombre]);
      await escribir(carpeta, `REPORTE ${nombre}.xlsx`, reg.archivos[reg.resumen.archivos.reporte.nombre]);
      return `${carpeta.name}\\${nombre}`;
    } catch (err) {
      console.warn(err);
      return null;
    }
  }
  async function guardarAhora(reg) {
    if (!soportaCarpeta) return;
    mensaje('#guardar-mensaje', '');
    try {
      if (!carpeta) {
        carpeta = await window.showDirectoryPicker({ id: 'corrector-tedef', mode: 'readwrite' });
        await guardarAjuste('carpeta', carpeta).catch(() => {});
        pintarCarpeta();
      }
      if (!(await pedirPermisoCarpeta())) { mensaje('#guardar-mensaje', 'Hace falta permiso para escribir en esa carpeta.', true); return; }
      const donde = await guardarEnCarpeta(reg);
      if (!donde) { mensaje('#guardar-mensaje', 'No se pudo guardar en esa carpeta. Elige otra con "Cambiar carpeta".', true); return; }
      reg.guardadoEn = donde;
      await guardarLote(reg).catch(() => {});
      mostrarGuardado(reg);
    } catch (err) {
      if (err && err.name !== 'AbortError') mensaje('#guardar-mensaje', 'No se pudo guardar en la carpeta.', true);
    }
  }
  function mostrarGuardado(reg) {
    const g = $('#guardado-en');
    g.hidden = !reg.guardadoEn;
    g.textContent = reg.guardadoEn ? `Listo: ${reg.guardadoEn}. En TEDEF abre esa carpeta, Ctrl + A y sube.` : '';
    $('#btn-guardar').textContent = reg.guardadoEn ? 'Guardar de nuevo' : 'Guardar carpeta para TEDEF';
  }
  $('#btn-guardar').addEventListener('click', () => { if (estado.registro) guardarAhora(estado.registro); });
  $('#btn-carpeta').addEventListener('click', async () => {
    try {
      carpeta = await window.showDirectoryPicker({ id: 'corrector-tedef', mode: 'readwrite' });
      await guardarAjuste('carpeta', carpeta);
      mensaje('#carpeta-mensaje', '');
    } catch (err) {
      if (err && err.name !== 'AbortError') mensaje('#carpeta-mensaje', 'No se pudo usar esa carpeta.', true);
    }
    pintarCarpeta();
  });
  $('#btn-carpeta-quitar').addEventListener('click', async () => {
    carpeta = null;
    await borrarAjuste('carpeta').catch(() => {});
    pintarCarpeta();
  });

  // ---------- resultado ----------
  function pintarResultado(reg) {
    const R = reg.resumen;
    estado.actual = reg.id; estado.registro = reg;
    liberarUrls();
    $$('.h-item').forEach((b) => (b.dataset.id === reg.id ? b.setAttribute('aria-current', 'true') : b.removeAttribute('aria-current')));
    const m = R.meta || {};
    if (m.ipress) $('#ipress-nombre').textContent = m.ipress;
    $('#r-eyebrow').textContent = reg.padre ? 'Lote · reenvío' : 'Lote';
    $('#r-lote').textContent = m.lote || '—';
    const chips = [
      m.iafas && ['IAFAS', m.iafas],
      m.periodo && ['Periodo', periodo(m.periodo)],
      m.envio && ['Envío', m.envio],
      ['Facturas', m.facturas ?? '—'],
      ['Corregido', fechaHora(reg.creado)],
    ].filter(Boolean);
    $('#r-chips').innerHTML = chips.map(([k, v]) => `<span class="chip">${esc(k)} <b>${esc(v)}</b></span>`).join('');

    const nAvisos = (R.avisos || []).length;
    const retirablesRec = new Set(retirables(R));
    const nPend = (R.pendientes || []).length;
    const nFacPend = new Set([...(R.pendientes || []).map((p) => p.factura), ...(R.verificacion || []).map((v) => v.split(':')[0].trim())]).size;
    const E = {
      listo: ['✓', 'Listo para enviar a TEDEF', (R.facturas_retiradas || []).length
        ? `Se retiraron ${(R.facturas_retiradas || []).length} factura(s) con error de código y el resto del lote cuadra.`
        : 'Todos los errores quedaron corregidos y la verificación final salió limpia.'],
      avisos: ['!', `${nAvisos} factura${nAvisos === 1 ? '' : 's'} con error de código`, retirablesRec.size ? 'Las tramas cuadran, pero TEDEF rechazaría el lote con esas facturas. Retíralas abajo.' : 'Las tramas cuadran. Hay códigos CIE10 que la clínica debe corregir.'],
      revisar: ['×', 'Revisar antes de enviar', `${nFacPend} factura${nFacPend === 1 ? '' : 's'} con problemas sin resolver. Míralos abajo antes de subir el lote.`],
    }[R.estado] || ['?', R.estado, ''];
    const est = $('#r-estado');
    est.hidden = !!R.reenvio;
    est.dataset.e = R.estado;
    est.innerHTML = `<span class="estado-ico" aria-hidden="true">${E[0]}</span><div><div class="estado-tit">${esc(E[1])}</div><div class="estado-sub">${esc(E[2])}</div></div>`;

    const c = R.conteo || {};
    const kpis = [
      ['Errores en el Excel', R.total_errores, ''],
      ['Corregidos', c.corregido || 0, 'ok'],
      ['Avisos de código', nAvisos, 'aviso'],
      ['Facturas por revisar', nFacPend, 'peligro'],
      ['Facturas en el lote', m.facturas ?? 0, ''],
    ];
    const fuera = (R.facturas_retiradas || []).length;
    if (fuera) kpis.splice(3, 0, ['Facturas retiradas', fuera, 'aviso']);
    $('#r-kpis').style.setProperty('--kpi-n', kpis.length);
    $('#r-kpis').innerHTML = kpis.map(([l, n, t]) => `<div class="kpi" data-t="${t}" data-cero="${n ? 0 : 1}"><span class="kpi-num">${esc(n)}</span><span class="kpi-lbl">${esc(l)}</span></div>`).join('');

    // avisos (los de medicamento/procedimiento se pueden retirar; CIE10 no)
    $('#b-avisos').hidden = !nAvisos;
    $('#c-avisos').textContent = nAvisos;
    $('#b-retiro').hidden = !retirablesRec.size;
    $('#retiro-todas').checked = true;
    mensaje('#mensaje-retiro', '');
    $('#r-avisos').innerHTML = (R.avisos || []).map((a) => {
      const puede = retirablesRec.has(a.factura) && (a.clave === 'medicamento' || a.clave === 'procedimiento');
      return `<li class="aviso${puede ? ' retirable' : ''}">
      ${puede ? `<input type="checkbox" class="sel-retiro" value="${esc(a.factura)}" checked aria-label="Retirar la factura ${esc(factura(a.factura))}">` : ''}
      <span class="aviso-fac">${esc(factura(a.factura))}</span>
      <span class="aviso-tipo">${esc(tipoAviso(a.tipo))} <code class="mono">${esc(a.codigo_observado)}</code></span>
      <span class="aviso-det">${a.dato_en_trama ? esc(a.dato_en_trama.replace('(la factura NO viene en este ZIP)', 'La factura no viene en este ZIP')) : ''}${a.coerror ? ` <code>coError ${esc(a.coerror)}</code>` : ''}${!puede ? '<br><span class="aviso-fijo">El CIE10 no se retira: se corrige en el sistema de la clínica.</span>' : ''}</span>
    </li>`; }).join('');

    // pendientes
    $('#b-pendientes').hidden = !nPend;
    const porFactura = new Map();
    for (const p of R.pendientes || []) {
      if (!porFactura.has(p.factura)) porFactura.set(p.factura, []);
      porFactura.get(p.factura).push(p);
    }
    $('#c-pendientes').textContent = porFactura.size;
    $('#r-pendientes').innerHTML = [...porFactura].map(([f, items]) => {
      const tipos = [...new Set(items.map((p) => limpiarTipo(p.tipo)))];
      return `<li class="pendiente"><div class="pend-cab"><b>${esc(factura(f))}</b><span>${esc(tipos.join(' · '))}</span></div>
        <details><summary>Ver detalle (${items.length})</summary><ul>${items.map((p) => `<li><b>${esc(limpiarTipo(p.tipo))}:</b> ${esc(p.detalle)}</li>`).join('')}</ul></details></li>`;
    }).join('');

    // facturas retiradas
    const ret = R.retiradas_detalle || [];
    $('#b-retiradas').hidden = !ret.length;
    $('#c-retiradas').textContent = new Set(ret.map((x) => x.factura)).size;
    $('#r-retiradas').innerHTML = ret.map((x) => `<li class="aviso"><span class="aviso-fac">${esc(factura(x.factura))}</span>
      <span class="aviso-tipo">${esc(tipoAviso(x.motivo))} <code class="mono">${esc(x.codigo)}</code></span></li>`).join('');

    // errores
    const errs = R.errores || [];
    $('#t-errores').textContent = errs.length;
    $('#p-errores').innerHTML = errs.length ? `<div class="tabla-envoltura"><table class="tabla">
      <thead><tr><th>Nº</th><th>Factura</th><th>Error</th><th>Valor observado</th><th>Resultado</th></tr></thead>
      <tbody>${errs.map((e, i) => `
        <tr class="fila" data-i="${i}" tabindex="0" aria-expanded="false">
          <td class="mono num">${esc(e.nro)}</td>
          <td class="mono">${esc(factura(e.factura))}</td>
          <td><span class="mono">${esc(e.coerror)}</span> ${esc(e.tabla)} · ${esc(campoCorto(e.campo))}</td>
          <td class="mono">${esc(e.valor)}</td>
          <td><span class="pill" data-c="${esc(e.categoria)}">${esc(CATEG[e.categoria] || e.categoria)}</span></td>
        </tr>
        <tr class="detalle" data-i="${i}" hidden><td colspan="5"><b>Qué se hizo:</b> ${esc(e.accion)}<br><b>Regla de la IAFAS:</b> ${esc(e.descripcion)}</td></tr>`).join('')}
      </tbody></table></div>` : '<p class="vacio">El Excel no trae errores.</p>';

    // cambios
    const cam = R.cambios || [];
    $('#t-cambios').textContent = cam.length;
    $('#p-cambios').innerHTML = cam.length ? `<div class="tabla-envoltura"><table class="tabla">
      <thead><tr><th>Factura</th><th>Dónde</th><th>Producto / servicio</th><th class="der">Antes</th><th></th><th class="der">Después</th></tr></thead>
      <tbody>${cam.map((c2, i) => {
        const d = parseFloat(c2.delta);
        return `<tr class="fila" data-i="c${i}" tabindex="0" aria-expanded="false">
          <td class="mono">${esc(factura(c2.factura))}</td>
          <td>${esc(c2.donde || 'Tabla 2')}</td>
          <td class="mono">${esc(c2.producto)}</td>
          <td class="mono der num">${esc(c2.antes)}</td>
          <td class="flecha" aria-hidden="true">→</td>
          <td class="mono der num">${esc(c2.despues)}${c2.delta ? ` <span class="${d >= 0 ? 'delta-pos' : 'delta-neg'}">(${esc(c2.delta)})</span>` : ''}</td>
        </tr>
        <tr class="detalle" data-i="c${i}" hidden><td colspan="6">${esc(c2.detalle)}</td></tr>`;
      }).join('')}</tbody></table></div>` : '<p class="vacio">No hizo falta cambiar ninguna trama.</p>';

    // verificación
    const v = R.verificacion || [];
    $('#p-verificacion').innerHTML = v.length
      ? `<p class="bloque-sub">Después de corregir, el sistema revisó todas las facturas del lote y encontró:</p><ul class="verif-lista">${v.map((x) => `<li class="mono">${esc(x)}</li>`).join('')}</ul>`
      : '<div class="verif-ok"><span class="estado-ico" style="background:var(--ok)" aria-hidden="true">✓</span><p>Se revisaron <b>todas</b> las facturas del lote, no solo las del Excel: Base Imponible, Monto Exonerado, suma de los campos de gasto contra las Tablas 3 y 4, y tolerancia de ±0.25 por línea y acumulada. Todo cuadra.</p></div>';

    // archivos
    const A = R.archivos;
    $('#zip-nombre').textContent = A.zip.nombre;
    $('#zip-meta').textContent = `${A.tramas.length} tramas · ${tam(A.zip.bytes)}`;
    const bz = $('#btn-zip'); bz.href = urlDe(A.zip.nombre); bz.download = A.zip.nombre;
    const br = $('#btn-reporte'); br.href = urlDe(A.reporte.nombre); br.download = A.reporte.nombre;
    $('#r-tramas').innerHTML = A.tramas.map((t) => {
      const u = urlDe(t.nombre);
      return `<li class="trama">
      <input type="checkbox" class="sel-trama" value="${esc(t.nombre)}" aria-label="Seleccionar ${esc(t.nombre)}">
      <div class="trama-txt" draggable="true" data-nombre="${esc(t.nombre)}" data-href="${esc(u)}" title="${esc(t.nombre)}">
        <div class="trama-tabla">${esc(t.tabla || t.nombre)}</div>
        <div class="trama-meta">${esc(t.nombre.slice(0, 4))} · ${t.bytes ? `${t.lineas} líneas` : 'vacía'}${t.lineas_cambiadas ? ` · <span class="cambio">${t.lineas_cambiadas} corregida${t.lineas_cambiadas === 1 ? '' : 's'}</span>` : ''}</div>
      </div>
      <a href="${esc(u)}" download="${esc(t.nombre)}">Bajar</a>
    </li>`;
    }).join('');
    $('#check-todos').checked = false;
    actualizarSeleccion();

    const al = $('#alerta-retirables');
    al.hidden = !retirablesRec.size;
    al.innerHTML = retirablesRec.size ? `<b>Todavía no es el lote final.</b> Tiene ${retirablesRec.size} factura(s) con error de código y TEDEF las rechazaría. Retíralas en "Avisos de código" y luego guarda la carpeta.` : '';
    $('#btn-guardar').disabled = false;
    mostrarGuardado(reg);
    $('#otras').open = !soportaCarpeta;
    pintarVeredicto(reg);
    prepararReenvio(reg);
    mostrar('resultado');
    seleccionarPestana('errores');
  }

  // ---------- retirar facturas con error de medicamento / procedimiento ----------
  $('#retiro-todas').addEventListener('change', (e) => { $$('.sel-retiro').forEach((c) => { c.checked = e.target.checked; }); });
  $('#r-avisos').addEventListener('change', (e) => {
    if (e.target.matches('.sel-retiro')) $('#retiro-todas').checked = $$('.sel-retiro').every((c) => c.checked);
  });
  $('#btn-retirar').addEventListener('click', async () => {
    const reg = estado.registro;
    const sel = $$('.sel-retiro').filter((c) => c.checked).map((c) => c.value);
    if (!reg) return;
    if (!estado.motorListo) { mensaje('#mensaje-retiro', 'El motor todavía no está listo. Espera a que arriba diga "Listo para corregir".', true); return; }
    if (!sel.length) { mensaje('#mensaje-retiro', 'Marca al menos una factura para retirar.', true); return; }
    if (!reg.originales) { mensaje('#mensaje-retiro', 'Este lote es antiguo y no guardó los archivos originales. Súbelo de nuevo.', true); return; }
    try {
      const padre = reg.padre ? await leerLote(reg.padre).catch(() => null) : null;
      const zipF = new File([reg.originales.zip], reg.entradas.zip, { type: 'application/zip' });
      const xlF = new File([reg.originales.excel], reg.entradas.excel);
      const nuevo = await correr(zipF, xlF, padre, 'Retirando facturas y generando el lote final…', sel);
      // el lote final reemplaza al anterior en el historial
      const hijos = (await todosLotes()).filter((l) => l.padre === reg.id);
      for (const h of hijos) { h.padre = nuevo.id; await guardarLote(h); }
      await borrarLote(reg.id);
      pintarResultado(nuevo);
      cargarHistorial();
    } catch (err) {
      mostrar('resultado');
      mensaje('#mensaje-retiro', err.message, true);
    }
  });

  // ---------- reenvío: veredicto ----------
  const ESTADO_ITEM = {
    resuelto: ['resuelto', 'Resuelto'],
    resuelto_por_confirmar: ['por_confirmar', 'Código cambiado'],
    fuera: ['retirada', 'Fuera del lote'],
    sigue: ['revisar', 'Sigue igual'],
    cambiado_invalido: ['revisar', 'Código nuevo inválido'],
  };
  function pintarVeredicto(reg) {
    const R = reg.resumen, V = R.reenvio;
    const b = $('#b-reenvio');
    b.hidden = !V;
    if (!V) return;
    b.dataset.v = V.veredicto;
    const pasa = V.veredicto === 'pasa';
    const T = pasa
      ? ['✓', 'PASA', 'Lo que observó la IAFAS quedó resuelto y el lote cuadra. Ya puedes enviarlo a TEDEF.']
      : ['×', 'NO PASA', 'Todavía hay algo por arreglar. Revisa los puntos marcados en rojo.'];
    $('#v-cab').innerHTML = `<span class="veredicto-ico" aria-hidden="true">${T[0]}</span><div><div class="veredicto-tit grande">${T[1]}</div><div class="veredicto-sub">${esc(T[2])}</div></div>`;
    $('#v-lote').hidden = V.mismo_lote;
    $('#v-lote').textContent = V.mismo_lote ? '' : `Ojo: este ZIP es del lote ${(R.meta || {}).lote}, pero lo subiste como reenvío del lote ${V.lote_anterior}.`;
    $('#v-items').innerHTML = V.items.length ? V.items.map((i) => {
      const [c, l] = ESTADO_ITEM[i.estado] || ['revisar', i.estado];
      return `<li class="v-item"><span class="mono">${esc(factura(i.factura))}</span>
        <span class="v-item-tipo">${esc(tipoAviso(i.tipo))} <code>${esc(i.codigo_antes)}</code></span>
        <span class="pill" data-c="${c}">${esc(l)}</span>
        <span class="v-item-det">${esc(i.detalle || '')}</span></li>`;
    }).join('') : '<li class="vacio">El envío anterior no tenía avisos de código.</li>';
    const nuevos = V.nuevos_avisos || [];
    $('#v-nuevos').hidden = !nuevos.length;
    $('#v-nuevos-lista').innerHTML = nuevos.map((a) => `<li class="v-item"><span class="mono">${esc(factura(a.factura))}</span>
      <span class="v-item-tipo">${esc(tipoAviso(a.tipo))} <code>${esc(a.codigo_observado)}</code></span>
      <span class="pill" data-c="revisar">Aviso</span>
      <span class="v-item-det">${esc(a.dato_en_trama || '')}</span></li>`).join('');
    const partes = [];
    if ((V.pendientes_resueltos || []).length) partes.push(`Pendientes del envío anterior que ya cuadran: ${V.pendientes_resueltos.map(factura).join(', ')}.`);
    if ((V.pendientes_ahora || []).length) partes.push(`Facturas que todavía no cuadran: ${V.pendientes_ahora.map(factura).join(', ')}.`);
    if (reg.entradas) partes.push(`Archivos usados: ${reg.entradas.zip} y ${reg.entradas.excel}.`);
    $('#v-pie').innerHTML = esc(partes.join(' ')) + (reg.padre ? ` <a href="#" data-ir="${esc(reg.padre)}">Ver el envío anterior</a>` : '');
  }
  $('#v-pie').addEventListener('click', (e) => {
    const a = e.target.closest('[data-ir]');
    if (!a) return;
    e.preventDefault();
    abrir(a.dataset.ir);
  });

  // ---------- reenvío: volver a subir ----------
  const reenv = { zip: null, excel: null };
  function prepararReenvio(reg) {
    const R = reg.resumen;
    reenv.zip = null; reenv.excel = null;
    pintarRanurasReenvio();
    const hace = R.reenvio ? R.reenvio.veredicto !== 'pasa' : R.estado !== 'listo';
    $('#b-volver').hidden = !hace;
    $('#form-reenvio').hidden = true;
    $('#btn-volver').hidden = false;
    mensaje('#mensaje-reenvio', '');
  }
  function pintarRanurasReenvio() {
    for (const [k, id] of [['zip', 'rzip'], ['excel', 'rexcel']]) {
      $(`#ranura-${id}`).dataset.vacia = reenv[k] ? '0' : '1';
      $(`#nombre-${id}`).textContent = reenv[k] ? reenv[k].name : 'Falta';
    }
    actualizarBotones();
  }
  const asignarReenvio = (files) => { clasificar(files, reenv, '#mensaje-reenvio'); pintarRanurasReenvio(); };
  $('#btn-volver').addEventListener('click', () => {
    $('#form-reenvio').hidden = false;
    $('#btn-volver').hidden = true;
    $('#b-volver').scrollIntoView({ behavior: 'smooth', block: 'center' });
  });
  $('#btn-cancelar-reenvio').addEventListener('click', () => { $('#form-reenvio').hidden = true; $('#btn-volver').hidden = false; });
  zonaArrastre($('#zona-reenvio'), asignarReenvio);
  $('#input-reenvio').addEventListener('change', (e) => { asignarReenvio(e.target.files); e.target.value = ''; });
  $$('[data-rquitar]').forEach((b) => b.addEventListener('click', () => { reenv[b.dataset.rquitar] = null; pintarRanurasReenvio(); }));
  $('#form-reenvio').addEventListener('submit', async (e) => {
    e.preventDefault();
    const anterior = estado.registro;
    if (!(reenv.zip && reenv.excel && anterior)) return;
    if (!estado.motorListo) { mensaje('#mensaje-reenvio', 'El motor todavía no está listo. Espera a que arriba diga "Listo para corregir".', true); return; }
    try {
      const reg = await correr(reenv.zip, reenv.excel, anterior, 'Verificando el lote corregido…');
      pintarResultado(reg);
      cargarHistorial();
    } catch (err) {
      mostrar('resultado');
      $('#form-reenvio').hidden = false; $('#btn-volver').hidden = true;
      mensaje('#mensaje-reenvio', err.message, true);
      $('#b-volver').scrollIntoView({ block: 'center' });
    }
  });

  // filas desplegables
  $('#vista-resultado').addEventListener('click', (e) => {
    const f = e.target.closest('tr.fila');
    if (!f) return;
    const d = f.parentElement.querySelector(`tr.detalle[data-i="${f.dataset.i}"]`);
    d.hidden = !d.hidden;
    f.setAttribute('aria-expanded', String(!d.hidden));
  });
  $('#vista-resultado').addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('tr.fila')) { e.preventDefault(); e.target.click(); }
  });

  // pestañas
  function seleccionarPestana(n) {
    $$('.pestana').forEach((p) => p.setAttribute('aria-selected', String(p.dataset.pestana === n)));
    for (const p of ['errores', 'cambios', 'verificacion']) $(`#p-${p}`).hidden = p !== n;
  }
  $$('.pestana').forEach((p) => p.addEventListener('click', () => seleccionarPestana(p.dataset.pestana)));

  // ---------- inicio ----------
  $('#btn-cancelar-proceso').addEventListener('click', () => {
    reiniciarMotor();
    mostrar('subir');
    mensaje('#mensaje-subir', 'Se canceló. El motor se está reiniciando; cuando diga "Listo para corregir", vuelve a pulsar Corregir lote.', true);
  });
  if (location.protocol === 'file:') {
    mensaje('#mensaje-subir', 'Abriste la página como archivo del disco y así no funciona. Entra por la dirección de Vercel, o ejecuta npm start y abre http://localhost:3000.', true);
  } else if (!window.Worker || !window.WebAssembly) {
    mensaje('#mensaje-subir', 'Este navegador es muy antiguo para el motor de corrección. Usa Chrome o Edge actualizados.', true);
  }
  iniciarMotor();
  pintarRanuras();
  pintarRanurasReenvio();
  cargarHistorial();
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
  (async () => {
    if (soportaCarpeta) { try { carpeta = (await leerAjuste('carpeta')) || null; } catch { carpeta = null; } }
    pintarCarpeta();
  })();
})();
