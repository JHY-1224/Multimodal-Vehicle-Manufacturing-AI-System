"""Back up, verify and restore knowledge into new directories; no source deletion.

Uses SQLite backup API before copying immutable original assets. Backups contain
private material and password hashes: keep them outside public releases.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def verify(folder):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'BACKUP.json').read_text())
    if manifest.get('contract')!='knowledge-backup-v1':raise ValueError('Unsupported backup contract')
    names=set()
    for item in manifest['files']:
        path=folder/item['path']
        if (item['path'] in names or path.is_symlink() or not path.resolve().is_relative_to(folder)
                or not path.is_file() or path.stat().st_size!=item['bytes'] or digest(path)!=item['sha256']):
            raise ValueError('Backup integrity or path verification failed')
        names.add(item['path'])
    if 'knowledge.sqlite3' not in names:raise ValueError('Database missing from backup')
    return manifest


def backup(root,output):
    root,output=Path(root).resolve(),Path(output).absolute()
    if output.exists() or output.is_symlink() or output.is_relative_to(root):raise ValueError('Use a new independent backup directory')
    source=root/'knowledge.sqlite3'
    if not source.is_file():raise ValueError('Knowledge database not found')
    output.mkdir(parents=True,mode=0o700)
    src=sqlite3.connect(f'file:{source}?mode=ro',uri=True)
    dst=sqlite3.connect(output/'knowledge.sqlite3')
    try:
        src.backup(dst)
        dst.commit()
        # A standalone snapshot must not change when a later process closes or
        # checkpoints it. sqlite3's context manager commits but does not close.
        dst.execute('PRAGMA journal_mode=DELETE')
        if dst.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Database backup integrity failed')
        assets=list(dst.execute('SELECT path,sha FROM assets'))
        records={r[0] for r in dst.execute('SELECT id FROM records')}
        calls={r[0] for r in dst.execute('SELECT id FROM calls')}
    finally:
        dst.close();src.close()
    for name,sha in assets:
        path=root/name
        if not path.resolve().is_relative_to(root) or path.is_symlink() or digest(path)!=sha:raise ValueError('Original integrity failed')
        target=output/name;target.parent.mkdir(parents=True,exist_ok=True,mode=0o700);shutil.copy2(path,target)
    for folder,pattern in [('previews','*.png'),('originals','*.receipt.json')]:
        for path in (root/folder).glob(pattern):
            if path.name.split('-')[0].split('.')[0] in records:
                target=output/folder/path.name;target.parent.mkdir(parents=True,exist_ok=True,mode=0o700);shutil.copy2(path,target)
    for path in (root/'model-responses').glob('*.json'):
        if path.stem in calls:
            target=output/'model-responses'/path.name
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700);shutil.copy2(path,target)
    files=[]
    for path in sorted(output.rglob('*')):
        if path.is_file():
            os.chmod(path,0o600)
            files.append({'path':str(path.relative_to(output)),'bytes':path.stat().st_size,'sha256':digest(path)})
    (output/'BACKUP.json').write_text(json.dumps({'contract':'knowledge-backup-v1','files':files},indent=2))
    os.chmod(output/'BACKUP.json',0o600)
    verify(output)
    return {'verified_files':len(files),'source_deleted':False}


def restore(folder,output):
    folder,output=Path(folder).resolve(),Path(output).absolute()
    manifest=verify(folder)
    if output.exists() or output.is_symlink():raise ValueError('Restore target must be new; never overwrite a knowledge library')
    output.mkdir(parents=True,mode=0o700)
    for item in manifest['files']:
        target=output/item['path'];target.parent.mkdir(parents=True,exist_ok=True,mode=0o700);shutil.copy2(folder/item['path'],target)
    # Old sessions cannot authorize access in a restored environment.
    db=sqlite3.connect(output/'knowledge.sqlite3')
    try:
        db.execute('DELETE FROM sessions')
        db.commit()
    finally:
        db.close()
    return {'restored':True,'sessions_invalidated':True,'source_deleted':False}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['backup','verify','restore']);p.add_argument('source',type=Path);p.add_argument('--output',type=Path)
    args=p.parse_args()
    if args.action!='verify' and args.output is None:p.error('--output required')
    result=verify(args.source) if args.action=='verify' else backup(args.source,args.output) if args.action=='backup' else restore(args.source,args.output)
    print(json.dumps({'status':'verified'} if args.action=='verify' else result))
