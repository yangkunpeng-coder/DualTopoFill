"""Release builds and exact source/toolchain identity for the evaluation."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from tools.config_loader import ROOT
from tools.toolchain_discovery import capture, sha


def library_path(directory, name):
    return directory / (f'{name}.dll' if os.name == 'nt' else f'lib{name}.so')


def source_hashes():
    paths = [ROOT / 'CMakeLists.txt', ROOT / 'run.py']
    for subdirectory in ('src', 'include', 'compare', 'tools', 'real_data', 'config'):
        paths.extend(p for p in (ROOT / subdirectory).rglob('*')
                     if p.is_file() and p.suffix in ('.c', '.h', '.py', '.toml')
                     and p.name != 'benchmark.local.toml' and '__pycache__' not in p.parts)
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}


def command(args, env, log):
    args = list(map(str, args))
    log('RUN ' + subprocess.list2cmdline(args))
    result = subprocess.run(args, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors='replace')
    if result.stdout.strip():
        lines = result.stdout.splitlines()
        if not result.returncode:
            lines = [line for line in lines if not line.lstrip().startswith(
                ('Note: including file:', '注意: 包含文件:'))]
        log('\n'.join(lines).rstrip(), console=False)
    if result.returncode:
        raise RuntimeError(f'Command returned {result.returncode}; see execution.log')


def build_tools(env, profile):
    result = {}
    for name in ('cmake', 'ninja', 'ctest'):
        executable = shutil.which(name, path=env['PATH'])
        if not executable:
            raise RuntimeError(f'{profile}: {name} missing from initialized environment')
        rc, output = capture([executable, '--version'], env)
        if rc:
            raise RuntimeError(f'{profile}: {name} version probe failed')
        result[name] = {'path': executable, 'version': output.splitlines()[0], 'sha256': sha(executable)}
    return result


def build_profile(profile, directory, compiler, env, tools, log):
    if sha(compiler['path']) != compiler['sha256']:
        raise RuntimeError('Compiler changed after discovery')
    cmake = tools['cmake']['path']
    command([cmake, '-S', ROOT, '-B', directory, '-G', 'Ninja',
             '-DCMAKE_C_COMPILER=' + compiler['path'], '-DCMAKE_BUILD_TYPE=Release',
             '-DCMAKE_TRY_COMPILE_CONFIGURATION=Release', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
             '-DCMAKE_MAKE_PROGRAM=' + tools['ninja']['path'], '-DDUALTOPOFILL_BUILD_COMPARISON=ON'], env, log)
    metadata_files = list(directory.glob('CMakeFiles/*/CMakeCCompiler.cmake'))
    if len(metadata_files) != 1:
        raise RuntimeError('Ambiguous CMake compiler identity')
    meta = dict(re.findall(r'^set\((CMAKE_C_\w+) "([^"]*)"\)$',
                           metadata_files[0].read_text(encoding='utf-8'), re.M))
    expected_id = {'msvc': 'MSVC', 'clang': 'Clang', 'clang_cl': 'Clang', 'gcc': 'GNU'}[profile]
    if (meta.get('CMAKE_C_COMPILER_ID') != expected_id
            or not os.path.samefile(meta['CMAKE_C_COMPILER'], compiler['path'])):
        raise RuntimeError(f'{profile}: CMake selected an unexpected compiler')
    if profile == 'msvc' and (meta.get('CMAKE_C_COMPILER_ARCHITECTURE_ID') != 'x64'
                              or env.get('VSCMD_ARG_TGT_ARCH', '').lower() != 'x64'):
        raise RuntimeError('MSVC x64 environment and build are required')
    if profile in ('clang_cl', 'clang'):
        frontend = 'MSVC' if profile == 'clang_cl' else 'GNU'
        if meta.get('CMAKE_C_COMPILER_FRONTEND_VARIANT') != frontend:
            raise RuntimeError(f'{profile}: unexpected compiler driver')
    command([cmake, '--build', directory], env, log)
    command([tools['ctest']['path'], '--test-dir', directory, '--output-on-failure'], env, log)
    paths = sorted(p for p in directory.iterdir() if p.suffix in ('.dll', '.so'))
    return {
        'directory': str(directory), 'configuration': 'Release', 'generator': 'Ninja',
        'compiler': compiler, 'build_tools': tools, 'build_metadata': meta,
        'compiler_commands': json.loads((directory / 'compile_commands.json').read_text(encoding='utf-8')),
        'build_description_sha256': sha(directory / 'build.ninja'),
        'binaries_sha256': {p.name: sha(p) for p in paths},
        'native_regression': 'PASS',
    }
