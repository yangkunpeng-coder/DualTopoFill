#!/usr/bin/env python3
"""Verify replacement dataset, then remove only explicitly identified obsolete synthetic artifacts."""
import argparse,json,os,re,shutil,stat
from pathlib import Path
from synthetic_benchmark import ROOT,DATA,load_data
FIXED=('benchmark_data','compare/reference_all_expected.csv.gz','tools/d3_data','tools/d3_data_v1_1','tools/d3_benchmark.py','tools/d3_benchmark_v1_1.py','tools/run_d3_benchmark.cmd','tools/run_d3_benchmark_v1_1.cmd','results/d3','results/d3_v1_1','results/complexity','results/dtf_special')
def safe(p):
    # Reject symlinks and Windows junctions/reparse points, including ancestors and descendants.
    for q in [p,*p.parents]:
        if q==ROOT.parent:break
        if q.exists() or q.is_symlink():
            st=q.lstat()
            if q.is_symlink() or getattr(st,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):raise RuntimeError('unsafe link: '+str(q))
    if p.is_dir():
        for base,ds,fs in os.walk(p,followlinks=False):
            for n in ds+fs:
                q=Path(base)/n;st=q.lstat()
                if q.is_symlink() or getattr(st,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):raise RuntimeError('unsafe descendant: '+str(q))
    if not p.resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('path escapes project: '+str(p))
def targets():
    paths=[ROOT/x for x in FIXED];results=ROOT/'results'
    if results.is_dir():
        safe(results)
        for p in results.iterdir():
            if not p.is_dir() or not re.fullmatch(r'\d{8}T\d{6}_\d+Z',p.name):continue
            safe(p)
            # Only the old run.py frozen synthetic mode, never custom/real data runs.
            try:e=json.loads((p/'environment.json').read_text(encoding='utf-8-sig'))
            except (OSError,ValueError):continue
            if e.get('scope') in ('full','fixed','stress') and 'custom_input_sha256' in e and e['custom_input_sha256'] is None:paths.append(p)
    paths=[p for p in paths if p.exists() or p.is_symlink()]
    for p in paths:safe(p)
    return paths

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--apply',action='store_true',help='irreversibly delete listed legacy synthetic artifacts');v=a.parse_args()
    if not (ROOT/'CMakeLists.txt').is_file() or not (ROOT/'include'/'dualtopofill.h').is_file():raise RuntimeError('not DualTopoFill root')
    load_data(DATA);paths=targets()
    print('Legacy synthetic cleanup '+('APPLY' if v.apply else 'PREVIEW'),flush=True)
    for p in paths:print('DELETE' if v.apply else 'WOULD DELETE',p.relative_to(ROOT),flush=True)
    if v.apply:
        for p in paths:
            if p.is_dir():shutil.rmtree(p)
            else:p.unlink()
        print('Legacy synthetic cleanup: PASS',flush=True)
    else:print('No files removed; use --apply to execute.',flush=True)
if __name__=='__main__':main()
