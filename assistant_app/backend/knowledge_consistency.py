"""Keep disputed grid counts out of positive context for pixel-identical views.

This detects Arabic-number 宫格 statements only. It neither counts objects nor
decides which model is correct, and never edits stored observations or sources.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
import re

from PIL import Image

GRID=re.compile(r'(?<![\d×xX*])([1-9]\d{0,2})\s*宫格')
NEGATED=re.compile(r'(不是|并非|非|无法确认|不能确认|不确定)(为|是)?$')
CONSISTENCY_RULE=('\nimage_consistency_conflicts是同一预览像素的识读分歧，不是正确答案。'
    'same_preview_pixels_as_uploaded_images只证明此次归一化预览像素一致，不证明原件所有细节一致或同一生产事件、对象、批次；未标记也不证明图像不同。'
    '有分歧且未核验的数量已从正向上下文隔离，只可在待核对差异中列出候选值，不得在正文开头按任一候选断言再补免责声明。'
    '先描述无争议的可见内容，并明确数量待核对；不能仅凭识读差异断言不同原件或版本，仍需核对原图。'
    '已人工确认的当前正文仍按适用范围引用，不以图像猜测改写人工修订。')


def grid_counts(text):
    return {int(m[1]) for m in GRID.finditer(text)
            if not NEGATED.search(text[max(0,m.start()-6):m.start()].strip())}


def has_grid_observations(current):
    return any(grid_counts(' '.join(v.get('visible_observations',[]))) for v in current.get('vision_evidence',[]))


def pixel_digest(path):
    with Image.open(path) as original:
        image=original.convert('RGB');image.thumbnail((1024,1024))
        return hashlib.sha256(str(image.size).encode()+image.tobytes()).hexdigest()


def project_same_preview_conflicts(current, references, preparations, root, image_paths):
    if not image_paths or not has_grid_observations(current):return current,[]
    root=Path(root).resolve();incoming={i+1:pixel_digest(path) for i,path in enumerate(image_paths)}
    scopes={};conflicts=[];disputed={}
    for index,ref in enumerate(references):
        payload=preparations.get(ref['record_id'])
        if not payload:continue
        target=ref.get('location','').split(' / 字符',1)[0]
        preview=ref.get('matched_preview') or ref.get('vector_location','')
        part=next((p for p in payload[1] if p['location']==target or
                   (preview.endswith('.png') and Path(p['path']).name==Path(preview).name)),None)
        if part is None:continue  # Never substitute another page or frame.
        path=root/part['path']
        if path.is_symlink() or not path.resolve().is_relative_to(root/'previews') or not path.is_file():continue
        digest=pixel_digest(path);orders=[i for i,value in incoming.items() if value==digest]
        if not orders:continue
        scopes[index]=orders
        content=current['knowledge_evidence'][index]['content']
        prior=grid_counts(content.split('不确定项与缺失背景：',1)[0])
        for order in orders:
            view=next((v for i,v in enumerate(current['vision_evidence'],1) if v.get('order',i)==order),None)
            now=grid_counts(' '.join(view.get('visible_observations',[]))) if view else set()
            if len(now)==len(prior)==1 and now!=prior:
                conflicts.append({'field':'grid_panel_count','image_order':order,'citation':f'[K{index+1}]',
                    'record_id':ref['record_id'],'current_model_candidates':sorted(now),
                    'reference_candidates':sorted(prior),'reference_body_reviewed':ref['status']=='published',
                    'same_preview_pixels':True,'resolution':'待人工核对，不自动选择正确数量'})
                disputed.setdefault(order,set()).update(now|prior)
    if not conflicts:return current,[]
    def replace(value,counts):
        if isinstance(value,str):return GRID.sub(lambda m:'宫格布局（数量待核对）' if int(m[1]) in counts
            and not NEGATED.search(value[max(0,m.start()-6):m.start()].strip()) else m[0],value)
        if isinstance(value,list):return [replace(v,counts) for v in value]
        if isinstance(value,dict):return {k:replace(v,counts) for k,v in value.items()}
        return value
    projected=deepcopy(current)
    for i,view in enumerate(projected['vision_evidence'],1):
        counts=disputed.get(view.get('order',i))
        if counts:projected['vision_evidence'][i-1]=replace(view,counts)
    for index,orders in scopes.items():
        item=projected['knowledge_evidence'][index];item['same_preview_pixels_as_uploaded_images']=orders
        counts=set().union(*(disputed.get(order,set()) for order in orders))
        if counts and references[index]['status']!='published':item['content']=replace(item['content'],counts)
    projected['image_consistency_conflicts']=conflicts
    return projected,conflicts
