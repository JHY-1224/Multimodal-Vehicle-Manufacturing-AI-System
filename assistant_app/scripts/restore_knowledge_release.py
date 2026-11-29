"""Restore a verified prelearned knowledge bundle without network or model calls.

Existing libraries are never replaced. Original bytes and learned records remain
unchanged; display previews are reconstructed locally and checked by pixel hash.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import sys
import tempfile
from types import SimpleNamespace
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
CONTRACT='knowledge-prelearned-bundle-v1'


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def safe_name(value):
    if (not isinstance(value,str) or not value or '\\' in value or '\x00' in value
            or PurePosixPath(value).is_absolute() or ':' in value
            or any(p in ('','.','..') for p in value.split('/'))):
        raise ValueError('Invalid bundle path')
    return value


def load_manifest(folder):
    folder=Path(folder).resolve();path=folder/'manifest.json'
    if path.is_symlink() or path.stat().st_size>2*1024*1024:raise ValueError('Invalid bundle manifest')
    spec=json.loads(path.read_text())
    if spec.get('contract')!=CONTRACT:raise ValueError('Unsupported knowledge bundle')
    if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}',spec.get('release_id','')):raise ValueError('Invalid release ID')
    for key,limit in [('records',3000),('semantic_ready',3000),('previews',10000)]:
        if type(spec.get(key)) is not int or not 0<=spec[key]<=limit:raise ValueError('Invalid bundle coverage')
    if spec['semantic_ready']>spec['records'] or not re.fullmatch(r'[0-9a-f]{64}',spec.get('archive_sha256','')):
        raise ValueError('Invalid bundle identity')
    if len(spec.get('parts',[]))>64 or not spec.get('parts'):raise ValueError('Invalid bundle parts')
    files={}
    for item in spec.get('files',[]):
        name=safe_name(item['path'])
        if name in files or not (name in ('knowledge.sqlite3','preview-plan.json','source-index.json','search-plan.json')
                or re.fullmatch(r'originals/[0-9a-f]{32}',name)):
            raise ValueError('Invalid or duplicate bundle file')
        if type(item['bytes']) is not int or not 0<=item['bytes']<=256*1024*1024:
            raise ValueError('Invalid bundle file size')
        if not re.fullmatch(r'[0-9a-f]{64}',item['sha256']):raise ValueError('Invalid bundle digest')
        files[name]=item
    if not {'knowledge.sqlite3','preview-plan.json','source-index.json'}.issubset(files):raise ValueError('Incomplete bundle')
    if spec.get('rebuild_search') and 'search-plan.json' not in files:raise ValueError('Missing search reconstruction plan')
    if len(files)>10000 or sum(v['bytes'] for v in files.values())>2*1024**3:raise ValueError('Bundle exceeds capacity')
    seen=set()
    for part in spec['parts']:
        name=safe_name(part['path'])
        if '/' in name or name in seen or not re.fullmatch(r'[a-zA-Z0-9_.-]+',name):raise ValueError('Invalid part name')
        seen.add(name)
        if type(part['bytes']) is not int or not 0<part['bytes']<=50_000_000:raise ValueError('Invalid part size')
        source=folder/name
        if source.is_symlink() or source.stat().st_size!=part['bytes'] or digest(source)!=part['sha256']:
            raise ValueError('Knowledge bundle part integrity failed')
    return spec,files


class PreviewTarget:
    def __init__(self,root):
        self.root=root;self.settings=SimpleNamespace(knowledge_pixels=80_000_000,knowledge_max_parts=128)
    def execute(self,sql,args):
        # Frozen appearance features are retained; a changed decoder fails the
        # pixel check before installation rather than silently updating indices.
        if sql!='INSERT OR REPLACE INTO image_features VALUES (?,?,?)':raise ValueError('Unexpected preview mutation')


def pixel_digest(path):
    from PIL import Image
    with Image.open(path) as image:
        pixels=image.convert('RGB')
        return hashlib.sha256(str(pixels.size).encode()+pixels.tobytes()).hexdigest()


def restore(folder,output):
    folder=Path(folder).resolve();output=Path(output).absolute()
    if output.exists() or output.is_symlink():raise ValueError('Knowledge target already exists; nothing replaced')
    spec,files=load_manifest(folder)
    output.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    staging=Path(tempfile.mkdtemp(prefix='.knowledge-seed-',dir=output.parent));root=staging/'knowledge';root.mkdir(mode=0o700)
    archive=staging/'knowledge.zip'
    with archive.open('xb') as dest:
        os.chmod(archive,0o600)
        for part in spec['parts']:
            with (folder/part['path']).open('rb') as source:
                for block in iter(lambda:source.read(1024*1024),b''):dest.write(block)
    if digest(archive)!=spec['archive_sha256']:raise ValueError('Combined knowledge archive integrity failed')
    with zipfile.ZipFile(archive) as bundle:
        infos=bundle.infolist()
        if len(infos)!=len(files) or len({i.filename for i in infos})!=len(infos):raise ValueError('Unexpected ZIP members')
        for info in infos:
            name=safe_name(info.filename);item=files.get(name)
            mode=stat.S_IFMT(info.external_attr>>16)
            if item is None or info.is_dir() or mode not in (0,stat.S_IFREG) or info.file_size!=item['bytes']:
                raise ValueError('Invalid archive entry')
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True,mode=0o700);h=hashlib.sha256();size=0
            with bundle.open(info) as source,path.open('xb') as dest:
                os.chmod(path,0o600)
                for block in iter(lambda:source.read(1024*1024),b''):
                    size+=len(block)
                    if size>item['bytes']:raise ValueError('Oversized archive entry')
                    h.update(block);dest.write(block)
            if size!=item['bytes'] or h.hexdigest()!=item['sha256']:raise ValueError('Extracted knowledge integrity failed')
    db=sqlite3.connect(f'file:{root}/knowledge.sqlite3?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Invalid knowledge database')
        for table in ('users','sessions','members','audit','budgets'):
            if db.execute('SELECT count(*) FROM '+table).fetchone()[0]:raise ValueError('Private runtime records found in bundle')
        rows=[dict(r) for r in db.execute('SELECT r.id,r.filename,r.state,a.path,a.sha FROM records r JOIN assets a ON a.id=r.asset_id')]
        if len(rows)!=spec['records'] or any(r['state'] not in ('ready','unknown') for r in rows):raise ValueError('Unexpected learned record state')
        for row in rows:
            if (not re.fullmatch(r'[0-9a-f]{32}',row['id']) or Path(row['filename']).name!=row['filename']
                    or not re.fullmatch(r'originals/[0-9a-f]{32}',row['path'])
                    or digest(root/row['path'])!=row['sha']):raise ValueError('Invalid original identity or path')
        if db.execute("SELECT count(*) FROM semantic_jobs WHERE state='ready'").fetchone()[0]!=spec['semantic_ready']:
            raise ValueError('Incomplete learned vectors')
        if db.execute("SELECT count(*) FROM embedding_calls WHERE state!='completed'").fetchone()[0]:raise ValueError('Unresolved embedding calls in bundle')
    finally:db.close()
    plan=json.loads((root/'preview-plan.json').read_text());assert isinstance(plan,dict)
    if set(plan)!={r['id'] for r in rows}:raise ValueError('Preview plan record mismatch')
    (root/'previews').mkdir(mode=0o700)
    from assistant_app.backend.knowledge_processing import image_parts
    target=PreviewTarget(root);count=0
    for row in rows:
        _,parts,_=image_parts(target,row,root/safe_name(row['path']))
        expected=plan[row['id']]
        if len(parts)!=len(expected):raise ValueError('Preview region count differs from the frozen plan')
        for actual,frozen in zip(parts,expected):
            name=Path(actual['path']).relative_to(root).as_posix()
            for key in ('location','raw_bounds','display_bounds','original_size','display_size','exif_orientation'):
                if actual[key]!=frozen[key]:raise ValueError('Preview geometry differs from the frozen plan')
            if name!=frozen['path'] or pixel_digest(Path(actual['path']))!=frozen['pixel_sha256']:
                raise ValueError('Preview pixels differ; preserve this attempt and use the pinned Pillow/decoder environment')
            count+=1
    if count!=spec['previews']:raise ValueError('Preview total mismatch')
    if spec.get('rebuild_search'):
        from assistant_app.backend.knowledge_store import terms
        search_plan=json.loads((root/'search-plan.json').read_text())
        if not isinstance(search_plan,list) or len(search_plan)>100000:raise ValueError('Invalid search plan')
        db=sqlite3.connect(root/'knowledge.sqlite3');db.row_factory=sqlite3.Row
        try:
            if db.execute('SELECT count(*) FROM search').fetchone()[0]:raise ValueError('Search index must be empty before reconstruction')
            chunks={r['id']:dict(r) for r in db.execute('SELECT c.id,c.text,r.filename,r.metadata FROM chunks c JOIN records r ON r.id=c.record_id')}
            if {r['id'] for r in search_plan}!=set(chunks) or len(search_plan)!=len(chunks):raise ValueError('Search coverage mismatch')
            for row in search_plan:
                chunk=chunks[row['id']];text=' '.join(terms(chunk['filename']+' '+chunk['metadata']+' '+chunk['text']))
                if hashlib.sha256(text.encode()).hexdigest()!=row['terms_sha256']:raise ValueError('Search terms differ from the frozen version')
                db.execute('INSERT INTO search(rowid,id,terms) VALUES (?,?,?)',(row['rowid'],row['id'],text))
            db.commit()
        finally:db.close()
    # Exclusive creation prevents replacing any existing library, even an empty
    # directory. An incomplete marker blocks startup if installation is interrupted.
    output.mkdir(mode=0o700)
    marker=output/'.seed-incomplete';marker.write_text(spec['release_id']);marker.chmod(0o600)
    for path in root.iterdir():path.rename(output/path.name)
    receipt={'release_id':spec['release_id'],'archive_sha256':spec['archive_sha256'],
             'records':len(rows),'previews':count,'semantic_ready':spec['semantic_ready'],
             'network_requests':0,'model_calls':0,'originals_replaced':False}
    (output/'seed-install.json').write_text(json.dumps(receipt,indent=2));(output/'seed-install.json').chmod(0o600)
    marker.unlink()  # Only our transient installation marker, never user data.
    # Keep the verified combined archive as recovery evidence outside the library.
    return receipt


def bootstrap(folder,data_dir):
    folder=Path(folder);target=Path(data_dir)/'knowledge'
    if not (folder/'manifest.json').is_file():return {'status':'not_bundled'}
    if (target/'.seed-incomplete').exists():raise ValueError('Previous knowledge import is incomplete; preserve it and choose a new data directory')
    if target.exists():return {'status':'existing_library_preserved'}
    return {'status':'restored',**restore(folder,target)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bundle-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();print(json.dumps(restore(a.bundle_dir,a.output),ensure_ascii=False))

if __name__=='__main__':main()
