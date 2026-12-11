#!/usr/bin/env python3
"""Prepare or safely rename TIGER data without changing source geometries."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from real_data.adapters.tiger import verify_prepared, sha256_file
from real_data.tiger_builder import FILES


def migrate(source, destination, data_dir):
    source, destination, data_dir = (Path(p).resolve() for p in (source, destination, data_dir))
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError('Source and destination must be separate directories')
    manifest, hashes, _ = verify_prepared(source, data_dir, list(FILES.values()))
    old_gpkg = manifest['geopackage']['file']
    provenance = dict(source_directory=str(source),
                      source_manifest_sha256=hashes['performance_dataset_manifest.json'],
                      source_checksum_manifest_sha256=sha256_file(source/'SHA256SUMS.txt'),
                      source_geopackage_file=old_gpkg,
                      source_geopackage_sha256=hashes[old_gpkg])
    # Validate all historical evidence, not just the adapter's required files.
    for name, digest in hashes.items():
        if name in ('.', '..', 'SHA256SUMS.txt') or '/' in name or '\\' in name:
            raise ValueError(f'Unsafe checksum filename: {name}')
        if sha256_file(source/name) != digest:
            raise ValueError(f'Historical checksum mismatch: {name}')
    if destination.exists():
        existing, new_hashes, _ = verify_prepared(destination, data_dir, list(FILES.values()))
        if (existing.get('naming_migration') != provenance or
                existing['geopackage']['file'] != 'TIGER.gpkg' or
                existing.get('dataset_name') != 'TIGER' or
                new_hashes['TIGER.gpkg'] != hashes[old_gpkg]):
            raise FileExistsError(f'Destination exists with different provenance: {destination}')
        for name, digest in new_hashes.items():
            if sha256_file(destination/name) != digest:
                raise ValueError(f'Destination checksum mismatch: {name}')
        print(f'TIGER prepared dataset already verified: {destination}', flush=True)
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    required = sum((source/name).stat().st_size for name in hashes)
    if shutil.disk_usage(destination.parent).free < required + 16*1024*1024:
        raise OSError('Insufficient free space for verified TIGER copy')
    # Stage under the destination parent; publish only after verification.
    with tempfile.TemporaryDirectory(prefix='.tiger-stage-', dir=destination.parent) as tmp:
        stage = Path(tmp)/'prepared'
        stage.mkdir()
        for name, digest in sorted(hashes.items()):
            if name == 'performance_dataset_manifest.json':
                continue
            target = 'TIGER.gpkg' if name == old_gpkg else name
            if name == 'B5_3_report.md':
                # Historical report remains byte-identical in source directory.
                # The new report below describes this naming-only operation.
                continue
            if target == 'TIGER_preparation_report.md':
                continue
            if (stage/target).exists():
                raise ValueError(f'Conflicting destination name: {target}')
            print(f'Copy: {name} -> {target}', flush=True)
            shutil.copyfile(source/name, stage/target)
            if sha256_file(stage/target) != digest:
                raise ValueError(f'Copy checksum mismatch: {target}')
        manifest['dataset_name'] = 'TIGER'
        manifest['title'] = 'TIGER geometry-qualified dataset'
        manifest['geopackage']['file'] = 'TIGER.gpkg'
        manifest['naming_migration'] = provenance
        (stage/'performance_dataset_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        (stage/'TIGER_preparation_report.md').write_text(
            '# TIGER preparation report\n\nNaming-only migration; no geometry, admission, or semantic mapping changes.\n\n'
            f'- Original prepared directory: `{source}`\n'
            f'- GeoPackage SHA-256 (unchanged): `{hashes[old_gpkg]}`\n'
            f'- Original manifest SHA-256: `{provenance["source_manifest_sha256"]}`\n'
            '- Historical reports and evidence remain in the original directory.\n\n'
            '## Original preparation counts\n\n```json\n'+json.dumps(manifest['counts'],ensure_ascii=False,indent=2)+'\n```\n', encoding='utf-8')
        (stage/'SHA256SUMS.txt').write_text(''.join(f'{sha256_file(p)}  {p.name}\n' for p in sorted(stage.iterdir())), encoding='utf-8')
        verify_prepared(stage, data_dir, list(FILES.values()))
        if destination.exists():
            raise FileExistsError(destination)
        stage.rename(destination)
    print(f'TIGER PREPARATION SUCCESS: {destination}', flush=True)
    return destination


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='mode', required=True)
    m = sub.add_parser('migrate', help='verified copy of existing prepared data')
    for arg in ('source', 'destination', 'data-dir'):
        m.add_argument('--'+arg, type=Path, required=True)
    b = sub.add_parser('build', help='build from an explicit completed topology audit')
    b.add_argument('--data-dir', type=Path, required=True)
    b.add_argument('--audit-dir', type=Path, required=True)
    b.add_argument('--out', type=Path, required=True)
    b.add_argument('--chunk-size', type=int, default=10000)
    sub.add_parser('self-test', help='run original builder self-test')
    a = p.parse_args()
    if a.mode == 'migrate':
        migrate(a.source, a.destination, a.data_dir)
    else:
        cmd = [sys.executable, str(ROOT/'real_data/tiger_builder.py')]
        if a.mode == 'self-test':
            cmd += ['--self-test']
        else:
            if a.chunk_size < 1:
                p.error('--chunk-size must be positive')
            cmd += ['--data-dir', str(a.data_dir), '--audit-dir', str(a.audit_dir), '--out', str(a.out), '--chunk-size', str(a.chunk_size)]
        subprocess.run(cmd, check=True)


if __name__ == '__main__':
    main()
