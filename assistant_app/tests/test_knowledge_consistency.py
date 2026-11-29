from copy import deepcopy
from pathlib import Path
from io import BytesIO
import json

from PIL import Image

from assistant_app.backend.knowledge_consistency import project_same_preview_conflicts,grid_counts
from assistant_app.tests.test_knowledge_free_access import free_setup
from assistant_app.tests.test_knowledge import PREFIX,batch,upload,ready
from assistant_app.tests.test_assistant import session,new,wait


def example(tmp_path,*,published=False,different=False,matched=True):
    root=tmp_path/'knowledge';(root/'previews').mkdir(parents=True)
    source=root/'previews/source.png';Image.new('RGB',(48,40),'white').save(source)
    upload=tmp_path/'upload.png';Image.new('RGB',(48,40),'blue' if different else 'white').save(upload)
    location='图片第2页/overview；原坐标[0, 0, 48, 40]'
    ref={'record_id':'source','status':'published' if published else 'source','kind':'text',
         'location':location if matched else '来源介绍','vector_location':location+' / 字符0'}
    current={'user_original_question':'请核对画面','vision_evidence':[{'order':1,'image_id':'original-input',
        'visible_observations':['画面为7宫格拼贴','有红色标题'],'uncertain_items':['不能确认9宫格']}],
        'knowledge_evidence':[{'citation':'[K1]','status':'人工审核知识' if published else '来源原文/模型观察，未经人工确认',
            'content':'模型可见观察：9宫格拼贴\n红色标题\n不确定项与缺失背景：不是7宫格'}]}
    prepared={'source':[[],[{'location':location,'path':'previews/source.png'}],'']}
    return root,source,upload,ref,current,prepared


def test_same_pixels_quarantine_conflicting_counts_without_rewriting_inputs(tmp_path):
    root,source,upload,ref,current,prepared=example(tmp_path);before=deepcopy(current)
    projected,conflicts=project_same_preview_conflicts(current,[ref],prepared,root,[upload])
    assert current==before and projected is not current
    assert conflicts[0]['current_model_candidates']==[7] and conflicts[0]['reference_candidates']==[9]
    assert projected['knowledge_evidence'][0]['same_preview_pixels_as_uploaded_images']==[1]
    assert '7宫格' not in projected['vision_evidence'][0]['visible_observations'][0]
    assert '9宫格' not in projected['knowledge_evidence'][0]['content'].split('不确定项')[0]
    assert '不是7宫格' in projected['knowledge_evidence'][0]['content']
    assert projected['vision_evidence'][0]['image_id']=='original-input'
    assert source.read_bytes()==upload.read_bytes()


def test_visual_similarity_or_other_page_is_not_same_pixel_evidence(tmp_path):
    for name,updates in [('different',{'different':True}),('wrong-page',{'matched':False})]:
        root,source,upload,ref,current,prepared=example(tmp_path/name,**updates)
        projected,conflicts=project_same_preview_conflicts(current,[ref],prepared,root,[upload])
        assert projected is current and conflicts==[]


def test_reviewed_body_remains_authoritative_and_original_model_is_not_overwritten(tmp_path):
    root,source,upload,ref,current,prepared=example(tmp_path,published=True)
    projected,conflicts=project_same_preview_conflicts(current,[ref],prepared,root,[upload])
    assert conflicts[0]['reference_body_reviewed']
    assert '9宫格' in projected['knowledge_evidence'][0]['content']
    assert '7宫格' not in projected['vision_evidence'][0]['visible_observations'][0]
    assert '7宫格' in current['vision_evidence'][0]['visible_observations'][0]


def test_unmapped_source_and_outside_preview_path_never_supply_identity_proof(tmp_path):
    root,source,upload,ref,current,prepared=example(tmp_path)
    prepared['source'][1][0]['path']=str(upload)
    projected,conflicts=project_same_preview_conflicts(current,[ref],prepared,root,[upload])
    assert projected is current and not conflicts


def test_grid_count_parser_does_not_compare_other_units_or_negated_candidates():
    assert grid_counts('不是7宫格；并非9宫格；净含量12mL；数量6瓶')==set()
    assert grid_counts('3×3宫格')==set()
    assert grid_counts('图像为9宫格拼贴')=={9}


def test_image_question_projects_conflict_but_keeps_both_original_records(free_setup):
    c,app,models,s,actor,base=free_setup;original=models.call;mode={'count':9}
    async def count_observation(kind,messages,json_mode=False):
        answer,info=await original(kind,messages,json_mode)
        if kind=='vision':
            value=json.loads(answer);value['visible_observations']=[f'画面为{mode["count"]}宫格拼贴']
            answer=json.dumps(value,ensure_ascii=False)
        return answer,info
    models.call=count_observation
    raw=BytesIO();Image.new('RGB',(48,40),'white').save(raw,format='PNG');raw=raw.getvalue()
    ident=upload(c,batch(c,base),'grid.png',raw).json()['id'];assert ready(c,ident)['state']=='ready'
    mode['count']=7;session(c);conversation=new(c)
    response=c.post('/api/assistant/uploads',data={'conversation_id':conversation},files=[('files',('query.png',raw,'image/png'))])
    assert response.status_code==200
    attachment=response.json()['attachments'][0]['id']
    response=c.post('/api/assistant/conversations/'+conversation+'/messages',json={
        'text':'请比对图片的宫格拼贴内容','attachment_ids':[attachment],'knowledge_base_ids':[base],'request_key':'same-pixel-grid-conflict'})
    result=wait(c,response.json()['request_id']);assert result['phase']=='done'
    assert result['metadata']['knowledge_consistency_conflicts'][0]['current_model_candidates']==[7]
    assert '7宫格' in result['vision'][0]['visible_observations'][0]
    current=json.loads(models.calls[-1][1][-1]['content'])
    assert '7宫格' not in current['vision_evidence'][0]['visible_observations'][0]
    assert '9宫格' not in current['knowledge_evidence'][0]['content'].split('不确定项')[0]
    row=c.get(PREFIX+'/records/'+ident).json()
    assert '9宫格' in json.dumps(row['revisions'][0]['content'],ensure_ascii=False)
