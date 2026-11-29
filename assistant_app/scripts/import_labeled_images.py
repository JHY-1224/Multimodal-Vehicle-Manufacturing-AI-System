"""Import a local image-caption JSONL manifest via the normal local knowledge API.

Preserves immutable originals, stable source identities and source trust markers.
Reruns resume by the API's existing event/fingerprint deduplication contract.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

PREFIX='/api/assistant/knowledge'
DATASET_ID='nev-manufacturing-reference-v1'


def metadata_for(row, dataset_id, names):
    reference='NEV-WEB-'+row['sha256']
    tags=list(dict.fromkeys([row['assigned_category']]+[names.get(i, f'分类编号 {i}') for i in row['category_ids']]))
    return {'source_system':'web-image-reference','source_session':dataset_id,
            'source_record':reference,'view':'source-asset','source_caption':row['caption'],'tags':tags,
            'notes':'互联网参考图；网页介绍和分类未经工艺事实确认；不是现场缺陷金标；许可尚未逐图核验。',
            'source_provenance':{'dataset_id':dataset_id,'reference_id':reference,
                'source_page':row.get('source_page',''),'image_url':row.get('original_url') or row.get('observed_preview_url',''),
                'sha256':row['sha256'],'resolution_kind':row['saved_kind'],
                'label_status':'source_caption_unverified','license_status':row.get('license_status','not_verified')}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('dataset',type=Path);p.add_argument('--report',type=Path,required=True)
    p.add_argument('--url',default='http://127.0.0.1:5302');p.add_argument('--base-id',required=True)
    p.add_argument('--dataset-id', default=DATASET_ID, help='用于续传的来源包标识，重复导入同一包时保持一致')
    p.add_argument('--sample-per-category',type=int,default=0)
    args=p.parse_args();parsed=urlsplit(args.url)
    dataset_id = args.dataset_id.strip()
    if not 1 <= len(dataset_id) <= 160:
        p.error('来源包标识必须在 1 至 160 字符之间')
    if (parsed.scheme not in ('http','https') or parsed.hostname not in ('127.0.0.1','localhost','::1')
            or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path.strip('/')):
        raise SystemExit('This local import tool accepts only an explicit loopback service origin.')
    dataset=args.dataset.resolve();args.report.mkdir(parents=True,exist_ok=True,mode=0o700)
    rows=[json.loads(line) for line in (dataset/'总清单.jsonl').read_text().splitlines()]
    names = {}
    for row in rows:
        category, name = row['assigned_category_id'], row['assigned_category']
        if names.setdefault(category, name) != name:
            raise ValueError(f'清单中分类编号 {category} 对应多个名称')
    prepared=[];manifest={};seen=set();count={}
    for number,row in enumerate(rows,1):
        path=(dataset/row['file']).resolve()
        if not path.is_relative_to(dataset) or path.is_symlink():raise ValueError('Image path escapes dataset')
        raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        if sha!=row['sha256'] or sha in seen:raise ValueError('Original integrity or duplicate image failed')
        seen.add(sha)
        label=(dataset/row['caption_file']).resolve()
        if not label.is_relative_to(dataset) or label.read_text().strip()!=row['caption']:raise ValueError('Caption mismatch')
        metadata=metadata_for(row,dataset_id,names)
        for key in (row['file'],path.name,dataset.name+'/'+row['file']):manifest[key]=metadata
        category=row['assigned_category_id'];count[category]=count.get(category,0)+1
        if args.sample_per_category and count[category]>args.sample_per_category:continue
        prepared.append((number,row,path,metadata))
    (args.report/'upload-metadata.json').write_text(json.dumps({'files':manifest},ensure_ascii=False,indent=2))
    with httpx.Client(base_url=args.url,timeout=90,trust_env=False,headers={'Origin':args.url}) as client:
        response=client.get(PREFIX+'/me');response.raise_for_status()
        client.headers['X-Knowledge-CSRF']=response.json()['csrf_token']
        batches={};done=0
        for number,row,path,metadata in prepared:
            category=row['assigned_category_id']
            if category not in batches:
                batch_key = hashlib.sha256(f'{dataset_id}:{category}'.encode()).hexdigest()
                result=client.post(PREFIX+'/batches',json={'base_id':args.base_id,
                    'title':f'网页参考图 · {category:02d} {names[category]}',
                    'request_key':'nev-images-'+batch_key})
                result.raise_for_status();batches[category]=result.json()['id']
            with path.open('rb') as source:
                result=client.post(PREFIX+'/uploads',data={'batch_id':batches[category],
                    'request_key':'nev-images-'+row['sha256'],
                    'metadata':json.dumps(metadata,ensure_ascii=False)},files={'file':(path.name,source,'application/octet-stream')})
            if result.status_code!=200:
                error={'reference':metadata['source_record'],'status':result.status_code,'error':result.text[:2000]}
                with (args.report/'import-errors.jsonl').open('a') as out:out.write(json.dumps(error,ensure_ascii=False)+'\n')
                raise RuntimeError('Import rejected; see private import-errors.jsonl; originals unchanged')
            entry={'number':number,'file':row['file'],'reference':metadata['source_record'],
                   'sha256':row['sha256'],'category':category,'batch_id':batches[category],**result.json()}
            with (args.report/'import-receipts.jsonl').open('a') as out:
                out.write(json.dumps(entry,ensure_ascii=False)+'\n');out.flush();os.fsync(out.fileno())
            done+=1
            if done%25==0 or done==len(prepared):print(json.dumps({'received':done,'selected':len(prepared)},ensure_ascii=False),flush=True)
    print(json.dumps({'accepted':done,'source_files_unchanged':True,'sample_per_category':args.sample_per_category},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
