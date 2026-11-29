"""Exercise import, image retrieval and review on an isolated, synthetic knowledge base."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import time
import uuid

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from run_live import API, FINAL, KB, ORIGIN, ROOT, checked, claims_expiry

sys.path.insert(0,str(ROOT))
from assistant_app.backend.app import create_app
from assistant_app.backend.nev_connection import ALIYUN_SOURCE, aliyun_settings

PHOTO_ID = "QA-VIS-7X9M"
REVISION_ID = "QA-KB-REVISION-7X9M"
ORIGINAL = "联调用车身外观检验色标仅为合成样例。当前校验标记是蓝莓纸签。"
CORRECTION = "联调用车身外观检验色标仅为合成样例。当前校验标记是琥珀纸签。"


def image_fixture():
    font = "/System/Library/Fonts/Hiragino Sans GB.ttc"
    picture = Image.new("RGB",(750,385),"#ffffff")
    draw = ImageDraw.Draw(picture)
    draw.rectangle((24,24,726,360),outline="#21454a",width=6,fill="#f4f7f5")
    draw.text((58,62),"车身外观检验联调样例",font=ImageFont.truetype(font,40),fill="#142630")
    draw.text((59,174),"样例编号",font=ImageFont.truetype(font,27),fill="#142630")
    draw.text((53,218),PHOTO_ID,font=ImageFont.truetype(font,58),fill="#142630")
    draw.ellipse((625,217,678,270),fill="#c17028")
    stream=BytesIO()
    picture.save(stream,format="PNG")
    return stream.getvalue()


def source_detail(client, ident):
    return checked(client.get(f"{KB}/records/{ident}"))


def wait_detail(client, ident, semantic=True):
    stop=time.monotonic()+135
    while time.monotonic()<stop:
        row=source_detail(client,ident)
        vector=(row.get("semantic") or {}).get("state")
        if row["state"]=="ready" and (not semantic or vector in {"ready","partial"}):
            return row
        if row["state"] in {"failed","unknown","awaiting_model","awaiting_budget"} or vector in {"failed","unknown","awaiting_budget"}:
            raise RuntimeError(f"{ident}: {row['state']} {row.get('detail')} semantic {row.get('semantic')}")
        time.sleep(.5)
    raise TimeoutError("knowledge record did not reach a ready state")


def search(client, base, query):
    return checked(client.post(KB + "/search",json={"base_ids":[base],"query":query,"limit":5}))


def upload(client,batch,request_key,name,data,source_record):
    return checked(client.post(KB+"/uploads",data={"batch_id":batch,"request_key":request_key,
        "metadata":json.dumps({"source_system":"isolated-smoke","source_session":"fixture-v1",
                               "source_record":source_record,"view":"original","station":"合成联调工位"})},
        files={"file":(name,data,"application/octet-stream")}))


def check_chat(client, base, artifact_id, image):
    client.headers["X-CSRF-Token"] = checked(client.post(API+"/session"))["csrf_token"]
    conv=checked(client.post(API+"/conversations"))["id"]
    attach=checked(client.post(API+"/uploads",data={"conversation_id":conv},
                               files={"files":("synthetic-paint.png",image,"image/png")}))["attachments"][0]["id"]
    result=checked(client.post(f"{API}/conversations/{conv}/messages",json={
        "text":"请读取上传的车身外观检验图上的样例编号，并从知识库引用相同图，说明是否为实际车辆记录。",
        "attachment_ids":[attach],"knowledge_base_ids":[base],"request_key":"lifecycle-"+uuid.uuid4().hex
    }))
    ident=result["request_id"]
    stop=time.monotonic()+180
    while time.monotonic()<stop:
        job=checked(client.get(f"{API}/requests/{ident}"))
        if job["phase"] in FINAL:
            break
        time.sleep(.7)
    else:
        raise TimeoutError("isolated image chat did not reach terminal state")
    refs=job["metadata"].get("knowledge_references",[])
    hits=[i for i,r in enumerate(refs,1) if r["record_id"]==artifact_id]
    cited={int(i) for i in re.findall(r'\[K(\d+)\]',job["answer"] or "")}
    result={"completed":job["phase"]=="done","fixture_text":PHOTO_ID in (job["answer"] or ""),
            "same_image_cited":bool(cited.intersection(hits)),
            "calls":[x["kind"] for x in job["metadata"].get("calls",[])],
            "attachment_available":client.get(f"{API}/attachments/{attach}").is_success,
            "no_false_expiry":not claims_expiry(job["answer"]),
            "retrieval":job["metadata"].get("knowledge_semantic_retrieval"),
            "answer":job["answer"],"error":job["error"],"attachment":attach}
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    folder=args.output.resolve()
    if not folder.is_relative_to(ROOT/"reports") or folder.exists():
        p.error("Choose a new, isolated output subfolder under reports/")
    folder.mkdir(parents=True,mode=0o700)
    settings=aliyun_settings(Path(ALIYUN_SOURCE.read_text().strip())).model_copy(update={"data_dir":folder/"runtime"})
    app=create_app(settings)
    checks={}
    report={"checks":checks,"fixture_only":True}
    try:
        with TestClient(app,base_url=ORIGIN,headers={"Origin":ORIGIN}) as client:
            actor=checked(client.get(KB+"/me"))
            checks["free_edition"]=not actor["auth_required"]
            client.headers["X-Knowledge-CSRF"]=actor["csrf_token"]
            base=checked(client.get(KB+"/bases"))[0]["id"]
            batch=checked(client.post(KB+"/batches",json={"base_id":base,"title":"隔离联调样例",
                                                       "request_key":"isolated-nev-v1"}))["id"]
            first=upload(client,batch,"isolated-text-v1","synthetic-paint.txt",ORIGINAL.encode(),REVISION_ID)
            text_id=first["id"]
            before=wait_detail(client,text_id)
            same=upload(client,batch,"isolated-text-v1","synthetic-paint.txt",ORIGINAL.encode(),REVISION_ID)
            checks["repeated_upload"]=same["deduplicated"] and same["id"]==text_id
            new_revision=checked(client.post(f"{KB}/records/{text_id}/revisions",json={
                "version":before["version"], "text":CORRECTION,"reason":"合成测试记录的受控变更"}))["revision_id"]
            pending_best=search(client,base,REVISION_ID)["items"][0]
            checks["pending_not_live"]=pending_best["status"]=="source" and "蓝莓纸签" in pending_best["text"] and "琥珀纸签" not in pending_best["text"]
            row=source_detail(client,text_id)
            def review(action,current):
                return checked(client.post(f"{KB}/records/{text_id}/review",json={
                    "version":current["version"],"revision_id":new_revision,"action":action,"reason":"仅对合成联调样例行使此操作"}))
            review("publish",row)
            hit=search(client,base,REVISION_ID)["items"][0]
            checks["published_revision_retrieved"]=hit["status"]=="published" and hit["revision_id"]==new_revision and "琥珀纸签" in hit["text"]
            review("withdraw",source_detail(client,text_id))
            checks["withdraw_removes_active_evidence"]=not search(client,base,REVISION_ID)["items"]
            review("restore",source_detail(client,text_id))
            checks["restore_approved_revision"]=search(client,base,REVISION_ID)["items"][0]["revision_id"]==new_revision
            checks["original_preserved"]=client.get(f"{KB}/records/{text_id}/original").content == ORIGINAL.encode()
            data=image_fixture()
            (folder/"合成验收图.png").write_bytes(data)
            artifact=upload(client,batch,"isolated-image-v1","synthetic-paint.png",data,"QA-IMAGE-FILE-7X9M")["id"]
            photo=wait_detail(client,artifact)
            checked_bytes=client.get(f"{KB}/records/{artifact}/original").content
            checks["image_original_preserved"]=hashlib.sha256(checked_bytes).digest()==hashlib.sha256(data).digest()
            checks["real_knowledge_ocr"]=any(c["state"]=="completed" for c in photo["calls"]) and any(
                PHOTO_ID in page["text"] for rev in photo["revisions"] for page in rev["content"])
            kb_original_path=settings.data_dir/"knowledge"
            from sqlite3 import connect
            with connect((kb_original_path/"knowledge.sqlite3").as_uri()+"?mode=ro",uri=True) as db:
                report["image_vectors"]=dict(db.execute("SELECT kind,count(*) FROM semantic_vectors WHERE record_id=? GROUP BY kind",(artifact,)))
            checks["image_vectors"]=report["image_vectors"].get("image",0)>0
            lookup=search(client, base,"车身外观检验样例编号")
            checks["hybrid_text_search"]=lookup["retrieval"]=="fts5_and_multimodal" and artifact in {x["record_id"] for x in lookup["items"]}
            result=check_chat(client,base,artifact,data)
            matches=app.state.knowledge.search_image(actor,[base],settings.data_dir/"images"/(result["attachment"]+".png"))
            checks["same_pixel_image_search"]=any(m["record_id"]==artifact for m in matches)
            checks["chat_reads_and_cites_image"]=result["completed"] and result["fixture_text"] and result["same_image_cited"] and result["calls"]==["vision","text"]
            checks["fresh_image_not_reported_expired"]=result["attachment_available"] and result["no_false_expiry"]
            report["chat"]=result
    except (RuntimeError,ValueError,TimeoutError,KeyError,AssertionError) as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
    finally:
        (folder/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False),flush=True)
    if "error" in report or not all(checks.values()):
        raise SystemExit(1)


if __name__=="__main__":
    main()
