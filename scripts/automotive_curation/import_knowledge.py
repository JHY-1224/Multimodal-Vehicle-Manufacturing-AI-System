"""Use the existing local API. Verify originals, sources and citations after indexing."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import time

import httpx

from build import lines, read_json
from scan import dump, filehash

PREFIX="/api/assistant/knowledge"
ORIGIN="http://127.0.0.1:5302"
BASE_TITLE="整车制造图文知识库"
BATCH_KEY="nev-curation-evidence-20261123-v1"
BATCH_TITLE="整车制造工艺 · 精选资料 20261123 v1"

CHECKS = {
    "车身涂装 喷涂 漆雾 流平 烘干": {"PA01","PA03","PA04","PA05"},
    "涂装鱼眼状小坑 修补漆形貌": {"PA07"},
    "高强钢冲压回弹 侧壁卷曲 卸载": {"ST01"},
    "一体压铸 铸件 在线检测 后地板": {"DC01"},
    "汽车车身点焊 电流 电压 力": {"BW02","BW03"},
    "整车总装淋雨线 完整性检查": {"AS02"},
    "牵引电机绕组 逆变器 电驱": {"DR01"},
    "电芯化成 电极 涂布 浆料": {"BA01","BA03"},
    "制造设备数据 MTConnect VIN 追溯": {"TR01"},
    "焊缝外观 照度 原始灰度 背景": {"WV01","WV02"},
    "数字图像相关 冲压 景深": {"SC03"},
    "电池焊缝强度和放行需要哪些证据": {"BA05","WV01","WV02"},
}


def call(client, method, endpoint, **kwargs):
    response = client.request(method, PREFIX+endpoint, **kwargs)
    response.raise_for_status()
    return response.json()


def approved_status(client):
    status=call(client,"GET","/status")
    if status["cloud_ingestion_enabled"] or status["semantic_embedding"]!="not_configured":
        raise RuntimeError("本批要求离线检索；检测到云知识库配置，终止申请")
    if status["processing_paused"]:
        raise RuntimeError("知识库处理暂停，应先检查本机状态")
    return status


def resolved_manifest(folder):
    manifest=list(lines(folder/"knowledge"/"入库清单.jsonl"))
    result={}
    for row in manifest:
        path=(folder/row["file"]).resolve()
        assert path.is_relative_to(folder) and not path.is_symlink()
        assert filehash(path)==row["sha256"]
        assert row["id"] not in result
        result[row["id"]]=(row,path)
    if not result:
        raise ValueError("入库清单为空")
    return result


def sources(row):
    return {"source_system":"automotive-curated-local",
            "source_session":BATCH_KEY,"source_record":BATCH_KEY+"-"+row["id"],
            "view":"curated-source","station":row["stage"],
            "source_caption":row["title"]+"。自撰参考资料，外部发布来源及适用边界见卡片。",
            "notes":"资料源已核对。标签和编写内容仅供只读查询；未作为现场工艺放行。",
            "tags":["整车制造工艺",row["stage"]],
            "source_provenance":{"dataset_id":BATCH_KEY,"reference_id":BATCH_KEY+"-"+row["id"],
                "source_page":row["source_link"],"sha256":row["sha256"],
                "resolution_kind":row["type"], "license_status":"local_reference_only"}}


def import_manifest(client, base, entries, backup):
    snapshot=read_json(backup/"BACKUP.json")
    assert snapshot["contract"]=="knowledge-backup-v1"
    for artifact in snapshot["files"]:
        assert filehash(backup/artifact["path"])==artifact["sha256"]
    approved_status(client)
    batch=call(client,"POST","/batches",json={"base_id":base["id"],"title":BATCH_TITLE,"request_key":BATCH_KEY})
    receipt={}
    for ident,(row,path) in entries.items():
        with path.open("rb") as stream:
            ack=call(client,"POST","/uploads",
                      data={"batch_id":batch["id"],"request_key":BATCH_KEY+"-"+ident,
                            "metadata":json.dumps(sources(row),ensure_ascii=False)},
                      files={"file":(path.name,stream,"application/octet-stream")})
        receipt[ident]=ack
    return batch["id"],receipt


def search(client, base, query):
    response=call(client,"POST","/search",json={"query":query,"base_ids":[base],"limit":8})
    items=response["items"]
    return [r["metadata"].get("source_record","").rsplit("-",1)[-1] for r in items],response


def verify(client, base, entries, batch_id):
    deadline=time.monotonic()+145
    must=set(entries)
    while True:
        records=call(client,"GET","/records", params={"base_id":base["id"],"batch_id":batch_id,"page_size":100})
        state=Counter(r["state"] for r in records["items"])
        if state.get("ready",0)==len(must) or time.monotonic()>=deadline or state.get("failed",0):
            break
        time.sleep(1)
    by_source={}
    for row in records["items"]:
        metadata=json.loads(row["metadata"]) if isinstance(row["metadata"],str) else row["metadata"]
        ident=metadata.get("source_record","").rsplit("-",1)[-1]
        by_source[ident]=(row,metadata)
    outcome={"base":base["id"],"batch":batch_id,"states":dict(state),
             "verified_original_downloads":0,"source_identifiers":{},"topic_searches":{}}
    if set(by_source)!=must or state!=Counter({"ready":len(must)}):
        outcome["failed_records"]=[(r["filename"],r["state"],r["detail"]) for r in records["items"] if r["state"]!="ready"]
        return outcome
    for ident,(row,metadata) in by_source.items():
        item,_=entries[ident]
        assert metadata["source_provenance"]["source_page"]==item["source_link"]
        assert row["active_revision"] and row["semantic_state"]=="disabled"
        detail=call(client,"GET","/records/"+row["id"])
        assert not detail["calls"]
        original=client.get(PREFIX+"/records/"+row["id"]+"/original")
        original.raise_for_status()
        from scan import sha
        assert sha(original.content)==item["sha256"]
        outcome["verified_original_downloads"]+=1
        ids,result=search(client,base["id"],metadata["source_record"])
        outcome["source_identifiers"][ident]={"matched":ids,
            "retrieval":result["retrieval"],"revision_id":row["active_revision"],"record_id":row["id"],
            "source_location":result["items"][0]["location"] if ids else None}
    for query,expected in CHECKS.items():
        ids,result=search(client,base["id"],query)
        outcome["topic_searches"][query]={"expected":sorted(expected),"actual":ids,
            "matched":bool(set(ids)&expected),"retrieval":result["retrieval"]}
    unrelated,_=search(client,base["id"],"zzqjvspx99 珊瑚礁章鱼潮汐")
    outcome["unrelated_query"]={"actual":unrelated,"matched":not unrelated}
    return outcome


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    p.add_argument("--apply",action="store_true")
    p.add_argument("--backup",type=Path)
    args=p.parse_args()
    folder=args.output.resolve()
    entries=resolved_manifest(folder)
    if not args.apply:
        print("离线清单校验",len(entries))
        return
    if not args.backup:
        p.error("--apply 需要已验收的知识库备份")
    with httpx.Client(base_url=ORIGIN,trust_env=False,timeout=30,headers={"Origin":ORIGIN}) as client:
        status=approved_status(client)
        bases=[r for r in call(client,"GET","/bases") if r["title"]==BASE_TITLE]
        if len(bases)!=1:
            p.error("未找到唯一整车知识库，请核对项目和服务")
        base=bases[0]
        me=call(client,"GET","/me")
        client.headers["X-Knowledge-CSRF"]=me["csrf_token"]
        batch_id,receipt=import_manifest(client,base,entries,args.backup)
        dump(folder/"audit"/"入库回执.json",receipt)
        result=verify(client,base,entries,batch_id)
        result["cloud_ingestion_enabled"]=status["cloud_ingestion_enabled"]
        dump(folder/"audit"/"入库验收.json",result)
    truth=[x["matched"]==[name] and x["retrieval"]=="source_identifier_exact"
           for name,x in result["source_identifiers"].items()]
    hit=[x["matched"] for x in result["topic_searches"].values()]
    print(json.dumps({"indexed":result["states"],"originals_verified":result["verified_original_downloads"],
                      "exact":sum(truth),"topics":sum(hit),"topics_total":len(CHECKS),
                      "no_hit":result.get("unrelated_query",{}).get("matched")},ensure_ascii=False),flush=True)
    if (len(truth)!=len(entries) or not all(truth) or sum(hit)!=len(CHECKS)
            or not result["unrelated_query"]["matched"]):
        raise SystemExit("部分验收未通过，参见入库验收")


if __name__=="__main__":
    main()
