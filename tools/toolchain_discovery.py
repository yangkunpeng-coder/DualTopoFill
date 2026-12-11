"""Discover C compiler profiles without mutating the parent shell or installing tools."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess

DRIVERS = {'msvc':'cl', 'clang_cl':'clang-cl', 'clang':'clang', 'gcc':'gcc'}


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def capture(command, env=None):
    p = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, errors='replace', timeout=30)
    return p.returncode, p.stdout.strip()


def vs_instances(hints):
    roots = [Path(x) for x in hints]
    if os.name != 'nt':
        return []
    vswhere = shutil.which('vswhere') or str(Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Microsoft Visual Studio/Installer/vswhere.exe')
    if Path(vswhere).is_file():
        rc, output = capture([vswhere, '-all', '-products', '*', '-format', 'json', '-utf8'])
        if rc == 0:
            try:
                instances = json.loads(output)
                instances.sort(key=lambda x:tuple(int(i) for i in x.get('installationVersion','0').split('.')),reverse=True)
                roots.extend(Path(x['installationPath']) for x in instances)
            except (ValueError, KeyError):
                pass
    if os.environ.get('VSINSTALLDIR'):
        roots.append(Path(os.environ['VSINSTALLDIR']))
    return list(dict.fromkeys(x.resolve() for x in roots if x.is_dir()))


def vs_environment(root):
    bat = root / 'Common7/Tools/VsDevCmd.bat'
    if not bat.is_file():
        raise FileNotFoundError(bat)
    # cmd /u emits UTF-16LE for SET; capture only environment output.
    comspec = os.environ.get('ComSpec', r'C:\Windows\System32\cmd.exe')
    command = f'"{comspec}" /d /u /s /c "call "{bat}" -arch=x64 -host_arch=x64 >nul && set"'
    p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f'VsDevCmd failed: {p.returncode}: {p.stderr.decode(errors="replace")}')
    env = {}
    for line in p.stdout.decode('utf-16-le', errors='replace').splitlines():
        k, sep, v = line.partition('=')
        if k and sep:
            env[k.upper()] = v
    if not env.get('VCTOOLSINSTALLDIR') or not env.get('WINDOWSSDKDIR'):
        raise RuntimeError('VsDevCmd did not initialize SDK/toolset')
    return env


def discover(config):
    """One selected executable per profile; record all candidates and probe errors.
    A manual override is strict. Environments are returned separately, not serialized.
    """
    base = dict(os.environ)
    roots = vs_instances(config['build']['vs_roots'])
    vs_envs, vs_errors = [], []
    for root in roots:
        try:
            vs_envs.append((root, vs_environment(root)))
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            vs_errors.append({'root':str(root),'error':str(e)})
    report, environments = {}, {}
    for name, driver in DRIVERS.items():
        cfg = config['toolchains'][name]
        row = report[name] = {'enabled':cfg['enabled'], 'driver':driver,'candidates':[], 'status':'DISABLED'}
        if not cfg['enabled']:
            continue
        if os.name != 'nt' and name in ('msvc','clang_cl'):
            if cfg.get('path'):
                row.update(status='INVALID_MANUAL',error='Windows-only profile')
            else:
                row.update(status='NOT_APPLICABLE')
            continue
        candidates = []
        def add(p, env, origin):
            if p and Path(p).is_file():
                p = str(Path(p).absolute()) # preserve clang driver basename (do not resolve symlinks)
                if not any(os.path.normcase(x[0]) == os.path.normcase(p) for x in candidates):
                    candidates.append((p,env,origin))
        exe = driver + ('.exe' if os.name == 'nt' else '')
        if cfg.get('path'):
            manual = Path(cfg['path'])
            env = base
            if name in ('msvc','clang_cl','clang') and vs_envs:
                match = next((e for r,e in vs_envs if manual.is_relative_to(r)),None)
                env = match or vs_envs[0][1]
            if name=='msvc' and env.get('VCTOOLSINSTALLDIR'):
                toolset=Path(env['VCTOOLSINSTALLDIR'])
                if not manual.is_relative_to(toolset):
                    row.update(status='INVALID_MANUAL',error='Manual cl.exe differs from initialized MSVC toolset; initialize its matching SDK/toolset first')
                    continue
            add(manual,env,'manual')
            if not candidates:
                row.update(status='INVALID_MANUAL',error=f'File not found: {manual}')
                continue
        else:
            # Prefer explicitly supplied search directories, then initialized VS, then PATH.
            for directory in cfg.get('search_dirs',[]):
                add(Path(directory)/exe, vs_envs[0][1] if vs_envs and name in ('msvc','clang_cl','clang') else base,'search_dirs')
            if name in ('msvc','clang_cl','clang'):
                for root,env in vs_envs:
                    add(shutil.which(driver,path=env.get('PATH','')),env,'vsdevcmd')
                    if name != 'msvc':
                        for p in (root/'VC/Tools/Llvm/x64/bin'/exe,root/'VC/Tools/Llvm/bin'/exe):
                            add(p,env,'vs-llvm')
            add(shutil.which(driver),base,'PATH')
            if os.name == 'nt' and name == 'gcc':
                for root in [Path(os.environ.get('SystemDrive','C:')+'/msys64'),Path(os.environ.get('SystemDrive','C:')+'/mingw64')]:
                    for sub in ('ucrt64/bin','mingw64/bin','bin'):
                        add(root/sub/exe,base,'common-location')
        for path,env,origin in candidates:
            entry = {'path':path,'origin':origin}
            row['candidates'].append(entry)
            try:
                rc, version = capture([path] if name == 'msvc' else [path,'--version'],env)
                if (name == 'msvc' and '19.' not in version) or (name != 'msvc' and rc != 0):
                    raise RuntimeError(f'Version probe failed: {version}')
                if name == 'msvc' and not (env.get('INCLUDE') and env.get('LIB')):
                    raise RuntimeError('MSVC requires initialized developer environment')
                entry['version'] = version.splitlines()[0] if version else ''
                entry['sha256'] = sha(path)
                if name != 'msvc':
                    _, target = capture([path,'-dumpmachine'] if name != 'clang_cl' else [path,'--version'],env)
                    entry['target_probe'] = target
                entry['status'] = 'FOUND'
                if name not in environments:
                    chosen = dict(env)
                    # Keep runtime dependencies available in the child environment only.
                    extra=[]
                    # VS may supply build tools even for GCC without importing
                    # the MSVC compiler/linker environment into the GCC profile.
                    for root in roots:
                        for d in ('Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin',
                                  'Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja'):
                            if (root/d).is_dir():extra.append(str(root/d))
                    chosen['PATH'] = os.pathsep.join([str(Path(path).parent),chosen.get('PATH',''),*extra])
                    row.update(status='FOUND',path=path,version=entry['version'],sha256=entry['sha256'],origin=origin,
                               sdk=chosen.get('WINDOWSSDKVERSION') or chosen.get('WindowsSDKVersion'),
                               toolset=chosen.get('VCTOOLSVERSION') or chosen.get('VCToolsVersion'))
                    environments[name] = chosen
            except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                entry.update(status='PROBE_FAILED',error=str(e))
        if name not in environments:
            row['status'] = 'INVALID_MANUAL' if cfg.get('path') else ('PROBE_FAILED' if candidates else 'NOT_FOUND')
    return {'profiles':report,'vs_initialization_errors':vs_errors}, environments
