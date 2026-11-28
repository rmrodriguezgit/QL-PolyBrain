// Proceso principal de Electron: autoconfigura el .venv (bootstrap.py),
// lanza el backend Python (main.py --ipc) y hace de puente JSON <-> renderer.
const { app, BrowserWindow, ipcMain } = require('electron');
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const readline = require('readline');

const ROOT = path.resolve(__dirname, '..');
let win = null;
let backend = null;

// Preferimos versiones con wheels de numpy disponibles.
const CANDIDATES = [process.env.POLYBRAIN_PYTHON, 'python3.12', 'python3.13', 'python3.14',
  'python3.11', 'python3.10', 'python3', 'python'].filter(Boolean);

function findPython() {
  for (const c of CANDIDATES) {
    const r = spawnSync(c, ['-c', 'import sys;print(sys.version_info[:2]>=(3,10))'], { encoding: 'utf8', env: childEnv() });
    if (r.status === 0 && r.stdout.trim() === 'True') return c;
  }
  return null;
}

const send = (msg) => { if (win && !win.isDestroyed()) win.webContents.send('backend', msg); };

// Ruido de macOS: Electron exporta MallocStackLogging* y el Python hijo avisa que no puede
// desactivarlo. Se elimina del entorno del hijo y, por si acaso, se filtra la línea.
const NOISE = /MallocStackLogging/;
function childEnv(extra = {}) {
  const env = { ...process.env, ...extra };
  for (const k of Object.keys(env)) if (k.startsWith('MallocStackLogging') || k === 'MallocNanoZone') delete env[k];
  return env;
}

function pipeJson(stream, onMsg) {
  readline.createInterface({ input: stream }).on('line', (line) => {
    if (NOISE.test(line)) return;
    try { onMsg(JSON.parse(line)); } catch { onMsg({ type: 'log', msg: line }); }
  });
}

function bootstrap() {
  return new Promise((resolve, reject) => {
    const py = findPython();
    if (!py) return reject(new Error('No se encontró Python ≥ 3.10'));
    send({ type: 'log', msg: `bootstrap con ${py}` });
    const p = spawn(py, [path.join(ROOT, 'bootstrap.py')], { cwd: ROOT, env: childEnv() });
    let venvPy = null;
    pipeJson(p.stdout, (m) => { if (m.type === 'venv') venvPy = m.python; send(m); });
    pipeJson(p.stderr, (m) => send({ type: 'log', level: 'warn', msg: m.msg || JSON.stringify(m) }));
    p.on('exit', (code) => (code === 0 && venvPy ? resolve(venvPy) : reject(new Error(`bootstrap salió con ${code}`))));
  });
}

function startBackend(py) {
  backend = spawn(py, ['main.py', '--ipc'], {
    cwd: ROOT,
    env: childEnv({ PYTHONUNBUFFERED: '1' }),
  });
  pipeJson(backend.stdout, send);
  pipeJson(backend.stderr, (m) => send({ type: 'log', level: 'warn', msg: m.msg || JSON.stringify(m) }));
  backend.on('exit', (code) => { send({ type: 'status', running: false, exited: code }); backend = null; });
}

function stopBackend() {
  if (!backend) return;
  const b = backend;
  try { b.stdin.write(JSON.stringify({ cmd: 'shutdown' }) + '\n'); } catch {}
  setTimeout(() => { if (!b.killed && b.exitCode === null) b.kill('SIGTERM'); }, 4000);
}

let venvPython = null;

function restartBackend() {
  const b = backend;
  send({ type: 'log', level: 'warn', msg: 'reiniciando backend para aplicar ajustes…' });
  const relaunch = () => { if (venvPython) startBackend(venvPython); };
  if (!b) return relaunch();
  b.once('exit', () => setTimeout(relaunch, 300));
  stopBackend();
}

ipcMain.on('cmd', (_e, msg) => {
  if (msg && msg.cmd === 'restart') return restartBackend();
  if (backend) backend.stdin.write(JSON.stringify(msg) + '\n');
});

app.whenReady().then(async () => {
  win = new BrowserWindow({
    width: 1600, height: 1000, title: 'PolyBrain // Trading System', backgroundColor: '#05070a',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false },
  });
  // Liberar memoria del renderer cuando la ventana se oculta/minimiza.
  win.on('minimize', () => win.webContents.session.clearCache());
  await win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  // La versión se muestra desde el arranque, sin esperar al backend.
  try { send({ type: 'app_version', version: require('fs').readFileSync(path.join(ROOT, 'VERSION'), 'utf8').trim() }); } catch {}
  try {
    venvPython = await bootstrap();
    startBackend(venvPython);
  } catch (e) {
    send({ type: 'log', level: 'error', msg: String(e) });
  }
});

app.on('before-quit', stopBackend);
app.on('window-all-closed', () => { stopBackend(); app.quit(); });
