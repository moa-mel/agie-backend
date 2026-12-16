#!/usr/bin/env python3
"""Guarded installer for the verified Phase 2 GitHub source layout."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil
import tempfile
import os

HERE = Path(__file__).resolve().parent

def blob(data):
    return hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backend', required=True, type=Path)
    parser.add_argument('--frontend', required=True, type=Path)
    parser.add_argument('--apply', action='store_true', help='Actually install; default is dry-run')
    args = parser.parse_args()
    roots = {'backend': args.backend.resolve(), 'frontend': args.frontend.resolve()}
    if not (roots['backend']/'manage.py').is_file() or not (roots['frontend']/'package.json').is_file():
        parser.error('Choose roots containing manage.py and package.json respectively')
    for necessary in ('ledger/accounting.py','ledger/relayer_client.py','ledger/migrations/0002_ledger_accounts.py'):
        if not (roots['backend']/necessary).is_file():
            parser.error('Phase 2 is required: missing '+necessary)
    changes, conflicts = [], []
    for item in json.loads((HERE/'manifest.json').read_text()):
        repo, path, previous = (item[k] for k in ('repo','path','previous_blob'))
        src, dest = HERE/repo/path, roots[repo]/path
        if dest.is_symlink() or not dest.resolve().is_relative_to(roots[repo]):
            conflicts.append(f'{repo}/{path}: unsafe path')
            continue
        data=src.read_bytes()
        if dest.exists():
            old=dest.read_bytes()
            if old==data:
                print('SKIP already installed',repo,path); continue
            # Recognize CRLF checkouts and a single added trailing newline only.
            normalized=old.replace(b'\r\n',b'\n')
            candidates=[old,normalized,normalized+b'\n']
            if normalized.endswith(b'\n'): candidates.append(normalized[:-1])
            if not previous or previous not in [blob(x) for x in candidates]:
                conflicts.append(f'{repo}/{path}: local source differs from audited version')
                continue
        elif previous:
            conflicts.append(f'{repo}/{path}: expected existing file missing')
            continue
        changes.append((repo,path,src,dest))
        print('REPLACE' if dest.exists() else 'ADD',repo,path)
    if conflicts:
        raise SystemExit('No files modified. Resolve these conflicts first:\n'+'\n'.join(conflicts))
    if not args.apply:
        print('Dry run only. Repeat with --apply after reviewing the file list.'); return
    if not changes:
        print('Nothing to install'); return
    backup=HERE/('backup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    for repo,path,src,dest in changes:
        if dest.exists():
            old=backup/repo/path
            old.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(dest,old)
    backup.mkdir(parents=True,exist_ok=True)
    (backup/'added-files.json').write_text(json.dumps([f'{repo}/{path}' for repo,path,src,dest in changes if not dest.exists()],indent=2))
    for repo,path,src,dest in changes:
        dest.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as f:
            tmp=Path(f.name);f.write(src.read_bytes())
        if dest.exists():
            os.chmod(tmp,dest.stat().st_mode & 0o777)
        else:
            os.chmod(tmp,0o644)
        tmp.replace(dest)
    print('Installed. Backups:',backup)

if __name__=='__main__': main()
