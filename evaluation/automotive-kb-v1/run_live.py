"""Exercise the running 5302 service against declared automotive cases."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

import httpx

ORIGIN = "http://127.0.0.1:5302"
API = "/api/assistant"
KB = API + "/knowledge"
ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/automotive/curation-20261123-v1"
FINAL = {"done", "failed", "cancelled", "interrupted"}


def checked(response):
    if not response.is_success:
        raise RuntimeError(f"{response.status_code} {response.text[:350]}")
    return response.json()


def claims_expiry(answer):
    return bool(re.search(r"原图(?:已经|已|已然)?过期|(?:附件|上传图像)(?:已经|已)过期",answer or ""))


def status(client):
    return checked(client.get(KB + "/status"))


def scenario(client, base, case, corpus, image_manifest):
    ident = case["id"]
    use_knowledge = case.get("knowledge", True)
    question = case["question"]
    report = {"id": ident, "question": question}
    started = time.monotonic()
    try:
        conversation = checked(client.post(API + "/conversations"))["id"]
        attachments = []
        if asset_id := case.get("image_id"):
            asset = image_manifest[asset_id]["images"][0]
            path = DATA / "vision" / asset["path"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == asset["sha256"]
            with path.open("rb") as f:
                upload = checked(client.post(API + "/uploads", data={"conversation_id": conversation},
                                       files={"files":("weld-reference.png", f, "image/png")}))
            attachments = [r["id"] for r in upload["attachments"]]
        job = checked(client.post(f"{API}/conversations/{conversation}/messages", json={
            "text": question, "attachment_ids": attachments, "knowledge_base_ids":[base] if use_knowledge else [],
            "request_key": "nevqa-" + uuid.uuid4().hex,
        }))["request_id"]
        deadline = started + 195
        while time.monotonic() < deadline:
            result = checked(client.get(f"{API}/requests/{job}"))
            if result["phase"] in FINAL:
                break
            time.sleep(.8)
        else:
            raise TimeoutError("live QA did not reach terminal state")
        answer = result["answer"] or ""
        meta = result["metadata"]
        refs = meta.get("knowledge_references", [])
        used = sorted({int(i) for i in re.findall(r"\[K(\d+)\]",answer)})
        ref_ids = [r["metadata"].get("source_record","").rsplit("-",1)[-1] for r in refs]
        checks = {"completed":result["phase"]=="done",
                  "terms":all(any(term.casefold() in answer.casefold() for term in group) for group in case["terms"]),
                  "valid_citations":all(1 <= i <= len(refs) for i in used),
                  "automotive_policy":meta.get("prompt_policy",{}).get("version")=="nev-assistant-v5"}
        verified_refs = []
        for cited in used:
            if not 1 <= cited <= len(refs):
                continue
            ref = refs[cited-1]
            if ref_ids[cited-1] not in corpus:
                continue
            item = corpus[ref_ids[cited-1]]
            if ref["metadata"]["source_provenance"]["source_page"] == item["source_link"]:
                source_api = client.get(f"{KB}/records/{ref['record_id']}/original")
                if source_api.is_success and hashlib.sha256(source_api.content).hexdigest()==item["sha256"]:
                    verified_refs.append(cited)
        if ref_id := case.get("source"):
            checks["expected_source_cited"] = any(ref_ids[cited-1]==ref_id for cited in verified_refs)
        if expected := case.get("retrieval"):
            checks["retrieval"] = meta.get("knowledge_semantic_retrieval")==expected
        if tokens := case.get("source_body_terms"):
            checks["cited_source_matches_body"] = any(
                ref_ids[i-1] == ref_id and all(token in refs[i-1]["text"] for token in tokens)
                for i in verified_refs
            )
        if case.get("mime"):
            checks["pdf_original"] = any(ref_ids[i-1]==case["source"] and refs[i-1]["filename"].endswith(".pdf")
                                         for i in verified_refs)
        if not use_knowledge:
            checks["knowledge_disabled"] = not refs and not used
        if case.get("must_not_supply_thickness"):
            checks["no_guessed_thickness"] = not re.search(r'\d+(?:\.\d+)?\s*(?:[μµu]m|微米|mm)',answer,re.I)
        if attachments:
            checks["fresh_attachment"] = all(client.get(f"{API}/attachments/{i}").is_success for i in attachments)
            checks["no_false_expiry"] = not claims_expiry(answer)
            checks["cloud_vision"] = bool(result["vision"]) and any(x.get("kind")=="vision" for x in meta.get("calls",[]))
        checks["real_text_call"] = any(x.get("kind")=="text" for x in meta.get("calls",[]))
        saved = checked(client.get(f"{API}/conversations/{conversation}"))
        checks["persisted_history"] = any(x["id"]==job and x["answer"]==answer for x in saved["messages"])
        report.update(request_id=job, phase=result["phase"], answer=answer, error=result.get("error"),
                      retrieval=meta.get("knowledge_semantic_retrieval"), citations=used,
                      reference_ids=ref_ids, verified_citations=verified_refs, checks=checks,
                      passed=all(checks.values()))
    except (httpx.HTTPError,RuntimeError,TimeoutError,ValueError,KeyError,AssertionError) as exc:
        report.update(passed=False,exception=f"{type(exc).__name__}: {exc}")
    report["elapsed_seconds"]=round(time.monotonic()-started,2)
    print(ident, "PASS" if report["passed"] else "FAIL", report["elapsed_seconds"],
          report.get("checks",report.get("exception")), flush=True)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--case", action="append")
    args=p.parse_args()
    cases=json.loads(Path(__file__).with_name("cases.json").read_text())
    if args.case:
        cases=[x for x in cases if x["id"] in args.case]
        assert len(cases)==len(args.case)
    corpus={x["id"]:x for l in (DATA/"knowledge/入库清单.jsonl").open() if (x:=json.loads(l))}
    images={x["id"]:x for l in (DATA/"vision/train.metadata.jsonl").open() if (x:=json.loads(l))}
    with httpx.Client(base_url=ORIGIN,trust_env=False,timeout=20,headers={"Origin":ORIGIN}) as client:
        capability=status(client)
        assert capability["cloud_ingestion_enabled"] and capability["semantic_embedding"]=="qwen3-vl-embedding"
        base=next(x["id"] for x in checked(client.get(KB+"/bases")) if x["title"]=="整车制造图文知识库")
        client.headers["X-CSRF-Token"]=checked(client.post(API+"/session"))["csrf_token"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda case: scenario(client,base,case,corpus,images),cases))
    summary={"time":datetime.now().isoformat(),"runtime":ORIGIN,"real_cloud":True,
             "passed":sum(r["passed"] for r in results),"total":len(results),"cases":results}
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n")
    print(summary["passed"],"/",summary["total"],flush=True)
    if summary["passed"] != summary["total"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
