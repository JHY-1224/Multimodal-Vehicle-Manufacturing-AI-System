"""Unverified source captions and tags, separate from visual observations."""
import json
from pathlib import Path
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from .schemas import Strict, VisionEvidence, ExtractedField

SOURCE_PARSER_VERSION='knowledge-evidence-v4'


class KnowledgeExtractedField(ExtractedField):
    # A source may contain a paragraph or long business/material name. Keep it
    # complete within the same bound as raw_text; do not shorten the evidence.
    value_text: str | None = Field(max_length=1000)


class KnowledgeVisionEvidence(VisionEvidence):
    # Source reading may enumerate a long diagram or many visible objects.
    # Preserve those observations, with the same field/length/type checks.
    # The historical chat and training contract remains capped at 20.
    visible_observations: list[str] = Field(min_length=1,max_length=100)
    extracted_fields: list[KnowledgeExtractedField] = Field(max_length=100)


def parse_knowledge_evidence(answer):
    """Keep uncertain OCR verbatim, without adopting a structured certain value."""
    value=json.loads(answer);changes=[]
    if isinstance(value,dict) and isinstance(value.get('extracted_fields'),list):
        for index,field in enumerate(value['extracted_fields']):
            # A provider occasionally repeats an OCR fragment as an extra key
            # beside all six valid fields. Only remove exact redundant copies
            # of the existing readable value; never repair a missing value,
            # infer text, accept a distinct payload, or discard the original.
            keys={'label','raw_text','value_text','unit_text','location','status'}
            if isinstance(field,dict) and keys.issubset(field):
                extra=set(field)-keys;text=field['value_text']
                if (extra and field['status']=='readable' and isinstance(text,str) and text
                        and all(isinstance(k,str) and len(k)>1 and k in text and field[k]==text for k in extra)):
                    changes.append({'field_index':index,'original_field':dict(field),
                        'reason':'完整六字段外的OCR键与现有可读值完全重复；保留原结构审计，不新增或改写文字事实'})
                    for key in extra:field.pop(key)
            if (isinstance(field,dict) and field.get('status') in ('uncertain','unknown')
                    and (field.get('value_text') is not None or field.get('unit_text') is not None)):
                changes.append({'field_index':index,'original_value_text':field.get('value_text'),
                    'original_unit_text':field.get('unit_text'),
                    'reason':'不确定/未知字段只保留原始文字，不采用结构化确定值或单位'})
                field['value_text']=None;field['unit_text']=None
    if isinstance(value,dict) and isinstance(value.get('uncertain_items'),list):
        for index,item in enumerate(value['uncertain_items']):
            # Some providers put a complete uncertain OCR field in this string
            # list. Preserve its full structured wording as an uncertainty;
            # never move it into readable fields or positive visual features.
            if isinstance(item,dict) and item.get('status') in ('uncertain','unknown'):
                checked=ExtractedField.model_validate(item)
                value['uncertain_items'][index]='待核结构化文字：'+json.dumps(checked.model_dump(),ensure_ascii=False)
                changes.append({'uncertain_item_index':index,'original_item':item,
                    'reason':'不确定OCR结构原样转录为待核说明，不作为可读字段或正向视觉事实'})
    return KnowledgeVisionEvidence.model_validate(value),changes


class SourceProvenance(Strict):
    dataset_id: str = Field('', max_length=160)
    reference_id: str = Field('', max_length=160)
    source_page: str = Field('', max_length=8000)
    image_url: str = Field('', max_length=8000)
    sha256: str = Field('', pattern=r'^(?:[a-f0-9]{64})?$')
    resolution_kind: str = Field('', max_length=80)
    label_status: Literal['source_caption_unverified'] = 'source_caption_unverified'
    license_status: str = Field('not_verified', max_length=100)

    @field_validator('source_page', 'image_url')
    @classmethod
    def public_reference(cls, value):
        if value:
            parsed=urlsplit(value)
            if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('来源链接必须是没有内嵌凭据的HTTP/HTTPS地址')
        return value


class SourceLabels(Strict):
    source_caption: str = Field('', max_length=8000)
    tags: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(default_factory=list,max_length=32)
    source_provenance: SourceProvenance | None = None


SOURCE_FIELDS=set(SourceLabels.model_fields)


def label_pages(metadata):
    caption=metadata.get('source_caption','')
    tags=metadata.get('tags',[])
    if not caption and not tags:return []
    text='来源介绍（网页原文，未经工艺事实确认）：\n'+caption
    if tags:text+='\n来源分类标签（检索分类，非缺陷结论）：'+ '、'.join(tags)
    provenance=metadata.get('source_provenance') or {}
    if provenance.get('reference_id'):text+='\n资料编号：'+provenance['reference_id']
    if provenance.get('source_page'):text+='\n来源网页：'+provenance['source_page']
    return [{'text':text,'location':'来源介绍与分类标签；未经人工确认',
             'source_kind':'unverified_source_labels',
             'semantic_text':caption+('\n分类：'+'、'.join(tags) if tags else '')}]


def focused_context(pages,kind,location,prepared=None):
    """Return the actual matched page/frame, with uncertainty kept in context."""
    offset=0;target=location
    if kind in ('image','appearance'):
        part=next((p for p in (prepared or [[],[]])[1] if Path(p['path']).name==location),None)
        if part:target=part['location']
        else:
            match=re.search(r'-p(\d+)-(.+)\.png$',location)
            if match:
                prefix=f'图片第{int(match[1])}页/{match[2]}；'
                target=next((p['location'] for p in pages if p['location'].startswith(prefix)),location)
    elif ' / 字符' in location:
        target,start=location.rsplit(' / 字符',1);offset=int(start)
    page=next((p for p in pages if p['location']==target),None)
    if page is None and len(pages)==1 and pages[0]['location'].startswith('人工修订'):page=pages[0]
    if page is None:raise ValueError('当前知识版本中无法定位检索命中的区域，未用其他区域代替')
    source_location=page['location']+(f' / 字符{offset}' if offset else '')
    text=page['text']
    try:value=json.loads(text)
    except ValueError:value=None
    if isinstance(value,dict) and isinstance(value.get('visible_observations'),list):
        visible=list(value['visible_observations'])
        visible += [f['label']+'：'+f['raw_text'] for f in value.get('extracted_fields',[])
                    if f.get('status')=='readable' and f.get('raw_text')]
        uncertain=list(value.get('uncertain_items',[]))+list(value.get('missing_context',[]))+list(value.get('warnings',[]))
        uncertain += ['待核文字 '+f['label']+'：'+f['raw_text'] for f in value.get('extracted_fields',[])
                      if f.get('status')!='readable' and f.get('raw_text')]
        facts='\n'.join(visible);cautions='\n'.join(uncertain)
        excerpt=facts[offset:offset+1500]
        result='模型可见观察／可读文字（未经人工确认）：\n'+excerpt+'\n不确定项与缺失背景：\n'+cautions[:1200]
        if len(facts)>offset+1500 or offset or len(cautions)>1200:
            result+='\n此处为限定长度节选，完整观察、不确定项和原图保留在本记录中。'
        return result,source_location
    if page.get('source_kind')=='unverified_source_labels':return text[:2500],source_location
    return text[offset:offset+2000]+('\n（当前版本节选，完整内容见原记录）' if offset or len(text)>offset+2000 else ''),source_location
