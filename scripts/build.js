// Prepara la carpeta public/ para publicar (Vercel) o abrir en local:
//   - copia el motor Python (Pyodide) desde node_modules a public/pyodide/
//   - empaqueta el corrector (carpeta python/) en public/corrector.zip
//   - escribe public/motor-config.js con la version (para no usar una copia vieja en cache)
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const crypto = require('node:crypto');

const RAIZ = path.join(__dirname, '..');
const PUBLICO = path.join(RAIZ, 'public');
const PYODIDE = path.dirname(require.resolve('pyodide/package.json'));
const ARCHIVOS_PYODIDE = ['pyodide.js', 'pyodide.asm.js', 'pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json'];

// ---- 1. Pyodide
fs.mkdirSync(path.join(PUBLICO, 'pyodide'), { recursive: true });
for (const f of ARCHIVOS_PYODIDE) fs.copyFileSync(path.join(PYODIDE, f), path.join(PUBLICO, 'pyodide', f));

// ---- 2. corrector.zip (ZIP con deflate)
const CRC = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
  return t;
})();
const crc32 = (b) => { let c = 0xffffffff; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };

function listar(dir, base = '') {
  const out = [];
  for (const n of fs.readdirSync(dir).sort()) {
    if (n === '__pycache__' || n.endsWith('.pyc')) continue;
    const p = path.join(dir, n), rel = base ? `${base}/${n}` : n;
    if (fs.statSync(p).isDirectory()) out.push(...listar(p, rel)); else out.push(rel);
  }
  return out;
}

const partes = [], central = [];
let offset = 0;
const hash = crypto.createHash('sha256');
const archivos = listar(path.join(RAIZ, 'python'));
for (const rel of archivos) {
  const datos = fs.readFileSync(path.join(RAIZ, 'python', rel));
  hash.update(rel).update(datos);
  const comp = zlib.deflateRawSync(datos, { level: 9 });
  const nombre = Buffer.from(rel, 'utf8');
  const crc = crc32(datos);
  const loc = Buffer.alloc(30);
  loc.writeUInt32LE(0x04034b50, 0); loc.writeUInt16LE(20, 4); loc.writeUInt16LE(0x0800, 6); loc.writeUInt16LE(8, 8);
  loc.writeUInt16LE(0, 10); loc.writeUInt16LE(0x21, 12); loc.writeUInt32LE(crc, 14);
  loc.writeUInt32LE(comp.length, 18); loc.writeUInt32LE(datos.length, 22); loc.writeUInt16LE(nombre.length, 26); loc.writeUInt16LE(0, 28);
  partes.push(loc, nombre, comp);
  const cen = Buffer.alloc(46);
  cen.writeUInt32LE(0x02014b50, 0); cen.writeUInt16LE(20, 4); cen.writeUInt16LE(20, 6); cen.writeUInt16LE(0x0800, 8);
  cen.writeUInt16LE(8, 10); cen.writeUInt16LE(0, 12); cen.writeUInt16LE(0x21, 14); cen.writeUInt32LE(crc, 16);
  cen.writeUInt32LE(comp.length, 20); cen.writeUInt32LE(datos.length, 24); cen.writeUInt16LE(nombre.length, 28);
  cen.writeUInt32LE(0, 30); cen.writeUInt32LE(0, 34); cen.writeUInt32LE(0, 38); cen.writeUInt32LE(offset, 42);
  central.push(cen, nombre);
  offset += 30 + nombre.length + comp.length;
}
const tamCentral = central.reduce((s, b) => s + b.length, 0);
const fin = Buffer.alloc(22);
fin.writeUInt32LE(0x06054b50, 0); fin.writeUInt16LE(archivos.length, 8); fin.writeUInt16LE(archivos.length, 10);
fin.writeUInt32LE(tamCentral, 12); fin.writeUInt32LE(offset, 16);
fs.writeFileSync(path.join(PUBLICO, 'corrector.zip'), Buffer.concat([...partes, ...central, fin]));

// ---- 3. version
const version = hash.digest('hex').slice(0, 12);
fs.writeFileSync(path.join(PUBLICO, 'motor-config.js'),
  `// generado por scripts/build.js\nself.CORRECTOR_VERSION = '${version}';\nself.PYODIDE_VERSION = '${require('pyodide/package.json').version}';\n`);

console.log(`Listo: public/pyodide (${ARCHIVOS_PYODIDE.length} archivos), public/corrector.zip (${archivos.length} archivos), version ${version}.`);
