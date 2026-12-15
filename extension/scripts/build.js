import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { execSync } from 'child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, '..');
const distDir = process.env.EXTENSION_DIST_DIR
  ? path.resolve(process.env.EXTENSION_DIST_DIR)
  : path.resolve(rootDir, 'dist');

function ensureDir(dir) {
  if (!fs.existsSync(dir)) {
    fs.mkdirSync(dir, { recursive: true });
  }
}

function copyFile(src, dest) {
  ensureDir(path.dirname(dest));
  fs.copyFileSync(src, dest);
}

console.log('[RESII Extension Build] Assembling distribution bundle...');
ensureDir(distDir);

const isProd =
  process.env.NODE_ENV === 'production' ||
  process.env.RESII_ENV === 'production' ||
  process.env.ENVIRONMENT === 'production';

const configuredApiUrl = (
  process.env.API_BASE_URL ||
  process.env.API_URL ||
  process.env.VITE_API_URL ||
  (isProd ? '' : 'http://127.0.0.1:8100')
).trim();

const configuredAppUrl = (
  process.env.FRONTEND_URL ||
  process.env.APP_URL ||
  process.env.VITE_APP_URL ||
  (isProd ? '' : 'http://localhost:5173')
).trim();

if (isProd && (!configuredApiUrl || !configuredAppUrl)) {
  throw new Error('Production extension build requires API_BASE_URL/API_URL and FRONTEND_URL/APP_URL to be explicitly set.');
}

const apiOrigin = new URL(configuredApiUrl).origin;
if (isProd && (apiOrigin.includes('localhost') || apiOrigin.includes('127.0.0.1'))) {
  throw new Error(`Production extension build cannot target local origin: ${apiOrigin}`);
}

// 1. Assemble manifest.json dynamically from manifest.json + ats_hosts.json
const baseManifest = JSON.parse(fs.readFileSync(path.join(rootDir, 'manifest.json'), 'utf8'));
const atsHosts = JSON.parse(fs.readFileSync(path.join(rootDir, 'ats_hosts.json'), 'utf8'));

const contentMatches = [...atsHosts.ats_matches];
if (!isProd && Array.isArray(atsHosts.dev_matches)) {
  contentMatches.push(...atsHosts.dev_matches);
}
baseManifest.content_scripts[0].matches = contentMatches;

const appOrigin = new URL(configuredAppUrl).origin;
const bridgeMatches = [`${appOrigin}/*`];
if (!isProd && appOrigin.startsWith('http://localhost:')) {
  const appPort = new URL(appOrigin).port;
  bridgeMatches.push(`http://127.0.0.1:${appPort}/*`);
}
baseManifest.content_scripts.push({
  matches: bridgeMatches,
  js: ['content/web-bridge.js'],
  run_at: 'document_idle'
});

const hostPermissions = [`${apiOrigin}/*`];
if (!isProd && apiOrigin.startsWith('http://127.0.0.1:')) {
  const port = new URL(apiOrigin).port;
  hostPermissions.push(`http://localhost:${port}/*`);
}
baseManifest.host_permissions = hostPermissions;
baseManifest.optional_host_permissions = ['https://*/*'];

fs.writeFileSync(path.join(distDir, 'manifest.json'), JSON.stringify(baseManifest, null, 2));

// 2. Copy popup assets
copyFile(path.join(rootDir, 'src', 'popup', 'index.html'), path.join(distDir, 'popup', 'index.html'));
copyFile(path.join(rootDir, 'src', 'popup', 'popup.css'), path.join(distDir, 'popup', 'popup.css'));

// 3. Copy real RESII icons from web/public (fallback to placeholder only if absent)
const projectRoot = path.resolve(rootDir, '..');
const webDir = path.resolve(projectRoot, 'web');
const webPublicDir = path.join(webDir, 'public');
const iconsDir = path.join(distDir, 'icons');
ensureDir(iconsDir);

const iconMap = {
  'icon16.png': path.join(webPublicDir, 'favicon-32x32.png'),
  'icon48.png': path.join(webPublicDir, 'favicon-32x32.png'),
  'icon128.png': path.join(webPublicDir, 'favicon-192x192.png'),
  'logo-icon.png': path.join(webPublicDir, 'logo-icon.png'),
};
for (const [destName, srcPath] of Object.entries(iconMap)) {
  const destPath = path.join(iconsDir, destName);
  if (fs.existsSync(srcPath)) {
    fs.copyFileSync(srcPath, destPath);
  } else if (!fs.existsSync(destPath)) {
    const dummyPng = Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
      'base64'
    );
    fs.writeFileSync(destPath, dummyPng);
  }
}

const storageCacheTtlSeconds = parseInt(
  process.env.EXTENSION_STORAGE_CACHE_TTL_SECONDS || '900',
  10
);

// 4. Bundle TypeScript modules via esbuild with env-injected API origin
console.log(`[RESII Extension Build] Bundling with API origin ${apiOrigin} (prod=${isProd})...`);
const esbuildCmd = `npx --prefix "${webDir}" esbuild`;
const defineFlags = `--define:__RESII_API_URL__=${JSON.stringify(JSON.stringify(configuredApiUrl))} --define:__RESII_APP_URL__=${JSON.stringify(JSON.stringify(configuredAppUrl))} --define:__RESII_STORAGE_TTL_SECONDS__=${Number.isFinite(storageCacheTtlSeconds) ? storageCacheTtlSeconds : 900}`;

execSync(
  `${esbuildCmd} "${path.join(rootDir, 'src/background/service-worker.ts')}" --bundle --format=esm ${defineFlags} --outfile="${path.join(distDir, 'background/service-worker.js')}"`,
  { stdio: 'inherit', cwd: projectRoot }
);
execSync(
  `${esbuildCmd} "${path.join(rootDir, 'src/content/index.ts')}" --bundle ${defineFlags} --outfile="${path.join(distDir, 'content/index.js')}"`,
  { stdio: 'inherit', cwd: projectRoot }
);
execSync(
  `${esbuildCmd} "${path.join(rootDir, 'src/content/web-bridge.ts')}" --bundle ${defineFlags} --outfile="${path.join(distDir, 'content/web-bridge.js')}"`,
  { stdio: 'inherit', cwd: projectRoot }
);
execSync(
  `${esbuildCmd} "${path.join(rootDir, 'src/popup/popup.ts')}" --bundle ${defineFlags} --outfile="${path.join(distDir, 'popup/popup.js')}"`,
  { stdio: 'inherit', cwd: projectRoot }
);

console.log('[RESII Extension Build] Bundle ready in extension/dist/');
