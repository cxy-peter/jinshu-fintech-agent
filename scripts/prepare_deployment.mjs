/** Copy the identical default runtime for local and Vercel; not private data or optional legacy engines. */
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

export const ROOT_FILES = ['index.py', 'requirements.txt', 'pyproject.toml',
  'vercel.json', '.python-version', '.vercelignore', 'scripts/build_unified.py', 'scripts/fetch_embedding.py',
  'jinshu/__init__.py', 'jinshu/tools.py', 'jinshu/fixtures.py', 'jinshu/model_config.py',
  'unified/__init__.py', 'unified/tools.py', 'unified/requirements.txt', 'sql/schema.sql', 'sql/benchmark.sql'];
export const ROOT_DIRS = ['core', 'data/synthetic'];
const TYPES = new Set(['.py', '.js', '.mjs', '.css', '.html', '.md', '.csv', '.json', '.txt', '.example']);
const SKIP_DIRS = new Set(['__pycache__', 'node_modules', 'private_corpus', 'private_reference',
  'workspace', 'models', 'uploads']);
export function included(relative) {
  const parts = relative.split(/[\\/]/);
  return !parts.some(x => x.startsWith('.') || SKIP_DIRS.has(x)) &&
    TYPES.has(path.extname(relative).toLowerCase()) && !/secret|credential/i.test(path.basename(relative));
}
/** Commit of the source tree, or '' when git is unavailable. Dirty trees are marked, never hidden. */
export function sourceCommit(source) {
  const run = args => spawnSync('git', args, { cwd: source, encoding: 'utf8', shell: false });
  const head = run(['rev-parse', 'HEAD']);
  if (head.status !== 0 || !/^[0-9a-f]{40}$/.test(head.stdout.trim())) return { commit: '', dirty: null };
  const status = run(['status', '--porcelain', '--untracked-files=no']);
  return { commit: head.stdout.trim(), dirty: status.status === 0 ? status.stdout.trim().length > 0 : null };
}
export function prepareDeployment(source, destination) {
  source = fs.realpathSync(source);
  destination = path.resolve(destination);
  // Never recursively copy into the source or overwrite an existing directory.
  if (destination === source || destination.startsWith(source + path.sep))
    throw new Error('Deployment directory must be outside the source tree.');
  if (fs.existsSync(destination)) throw new Error('Deployment destination already exists.');
  const parent = fs.realpathSync(path.dirname(destination));
  if (parent === source || parent.startsWith(source + path.sep))
    throw new Error('Deployment parent resolves into the source tree.');
  fs.mkdirSync(destination);
  const hashes = {};
  function copy(relative, explicit = false) {
    // Reject symlinked components, including ancestors of explicitly allowed files.
    let at = source;
    for (const component of relative.split('/')) {
      at = path.join(at, component);
      if (fs.lstatSync(at).isSymbolicLink()) throw new Error('Runtime symlink rejected: ' + relative);
    }
    const input = path.join(source, relative), stat = fs.lstatSync(input);
    if (stat.isDirectory()) {
      for (const item of fs.readdirSync(input).sort()) {
        if (item.startsWith('.') || SKIP_DIRS.has(item)) continue;
        copy(relative + '/' + item);
      }
      return;
    }
    if (!stat.isFile() || (!explicit && !included(relative))) return;
    const content = fs.readFileSync(input), output = path.join(destination, relative);
    fs.mkdirSync(path.dirname(output), { recursive: true });
    fs.writeFileSync(output, content);
    hashes[relative] = createHash('sha256').update(content).digest('hex');
  }
  try {
    for (const name of ROOT_FILES) copy(name, true);
    for (const name of ROOT_DIRS) copy(name);
    for (const name of ['core/app.py', 'core/provider.py', 'core/web/index.html',
      'core/web/app.js', 'jinshu/tools.py', 'data/synthetic/documents.json']) {
      if (!hashes[name]) throw new Error('Required full-runtime file missing: ' + name);
    }
    fs.writeFileSync(path.join(destination, 'release-manifest.json'), JSON.stringify({
      canonical_repository: 'cxy-peter/jinshu-fintech-agent',
      source_commit: sourceCommit(source).commit, source_dirty: sourceCommit(source).dirty,
      entrypoint: 'index:app', mode: 'core', files: hashes,
      scope: 'source packaging only; no cloud deployment or inference verified'
    }, null, 2));
    return hashes;
  } catch (error) {
    fs.rmSync(destination, { recursive: true, force: true });
    throw error;
  }
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const destination = process.argv[2];
  if (!destination) { console.error('Usage: node scripts/prepare_deployment.mjs <new-directory>'); process.exitCode = 1; }
  else {
    try {
      const source = fileURLToPath(new URL('..', import.meta.url));
      const files = prepareDeployment(source, destination);
      console.log(`Staged ${Object.keys(files).length} runtime files. No network calls made.`);
    } catch (error) { console.error(error.message); process.exitCode = 1; }
  }
}
