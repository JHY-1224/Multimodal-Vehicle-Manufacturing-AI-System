"""Validate train/holdout contracts, archive evidence, and one decision per input record."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from build import OPENZDM, lines, read_json
from scan import dump, filehash, jsonl, sha

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"day1"))
from pipeline import read_messages, verified_rows
from multimodal.dataset import conversation, load_records


def verify_text(folder):
    training,manifest=verified_rows(folder/"text")
    counts={}; seen=set(); families={}; questions=set()
    for split in ("train","validation","test"):
        msgs=read_messages(folder/"text"/f"{split}.messages.jsonl")
        same=folder/"text"/f"{split}.chatml.jsonl"
        assert len(msgs)==len(read_messages(same))
        assert filehash(same)==filehash(folder/"text"/f"{split}.messages.jsonl")
        meta=list(lines(folder/"text"/f"{split}.provenance.jsonl"))
        for row,proof in zip(msgs,meta,strict=True):
            assert proof["id"] not in seen and proof["split"]==split
            seen.add(proof["id"])
            assert proof["allow_training"]==(split=="train")
            assert proof["expert_reviewed"] is False
            assert sha(row["messages"][-1]["content"].encode())==proof["answer_sha256"]
            assert proof["references"]
            assert row["messages"][-2]["content"] not in questions
            questions.add(row["messages"][-2]["content"])
            for family in proof["source_groups"]:
                assert families.setdefault(family,split)==split
            for ref in proof["references"]:
                assert ref["source_url"].startswith("https://") and ref["title"]
        counts[split]=len(msgs)
    assert counts["train"]==len(training)==manifest["train_rows"]
    return {"rows":counts,"unique_source_groups":len(families),"family_cross_split":0,
            "approval_scope":manifest["approval_scope"]}


def verify_vision(folder):
    manifests={name:load_records(folder/"vision"/path,allow_unreviewed=True) for name,path in
               [("train","train.metadata.jsonl"),("source_holdout","上游留出核查.jsonl")]}
    pix=set(); ids=set(); recognized=Counter(); records=Counter()
    for use,rows in manifests.items():
        for row in rows:
            assert row["id"] not in ids
            ids.add(row["id"])
            assert row["expert_reviewed"] is False
            assert row["allow_training"]==(use=="train")
            assert row["images"][0]["sha256"] not in pix
            pix.add(row["images"][0]["sha256"])
            msg=conversation(row)["messages"]
            assert msg[-1]["role"]=="assistant" and msg[-1]["content"][0]["text"]==row["answer"]
            assert [piece["type"] for piece in msg[-2]["content"]]==["text","image"]
            assert msg[-2]["content"][1]["image"].mode=="RGB"
            records[use+"/"+row["source_family"]]+=1
            if row["source_family"]==OPENZDM:
                assert row["license"]=="CC BY 4.0"
                assert row["archive_member"].split("/")[1]==row["upstream_label"]
                assert row["benchmark_independent"] is False
                recognized[row["split"]+"/"+row["upstream_label"]]+=1
    kb=list(lines(folder/"knowledge"/"入库清单.jsonl"))
    active=set()
    for entry in kb:
        assert filehash(folder/entry["file"])==entry["sha256"]
        for img in entry.get("source_assets",[]):
            assert img["sha256"] not in pix and img["sha256"] not in active
            active.add(img["sha256"])
    return {"rows":dict(records),"source_labels":dict(recognized),"cross_manifest_exact_sha256_matches":0,
            "kb_figure_images":len(active),"benchmark_independent":False}


def record_image_decisions(folder,audit):
    content=list(lines(folder/"audit"/"图片候选审阅.jsonl"))
    selected={(x["source"],x["member"],x["archive"]):x for x in content}
    knowledge={image["id"]:entry["id"] for entry in lines(folder/"knowledge"/"入库清单.jsonl")
               for image in entry.get("source_assets",[])}
    paths=sorted((folder/"work"/"images").glob("all-*.jsonl"))
    cnt=Counter(); unique=set(); short=Counter(); totals=Counter()
    output=folder/"audit"/"全量图片筛选.jsonl"
    with output.open("w",encoding="utf-8") as stream:
        for path in paths:
            for row in lines(path):
                key=(row["source"],row["member"],row["archive"])
                choice=selected.get(key)
                identical=row["sha256"] in unique
                unique.add(row["sha256"])
                if choice and choice["id"] in knowledge:
                    decision,why="kb_visual_reference","独立图文证据卡 "+knowledge[choice["id"]]
                elif choice:
                    decision,why=choice["decision"],choice["reason"]
                elif identical:
                    decision,why="duplicate_original","相同字节的副本；原包不删除"
                elif row["source"]=="painted-metal-1":
                    decision,why="out_of_domain","没有整车工位或车身部件证据，排除主集"
                elif row["source"] in {"carpaint-pmd","autovi-1.0.0"}:
                    decision,why="rights_restricted_reference","按来源留研究原件，未逐张语义复审"
                else:
                    decision,why="not_sampled","仅机器校验及指纹检查，未单独目视复审"
                if row["source"]==OPENZDM:
                    group="/".join(row["label"])
                    totals[group]+=1
                    if row["width"]<180:
                        short[group]+=1
                cnt[decision]+=1
                out={**row,"decision":decision,"reason":why,"visually_inspected":choice is not None,
                    "byte_duplicate":identical}
                stream.write(json.dumps(out,ensure_ascii=False)+"\n")
    assert len(unique)==audit["images"]["unique_image_count"]
    assert sum(cnt.values())==audit["images"]["archive_file_count"]
    return {"decisions":dict(cnt),"sha256":filehash(output),"unique_image_files":len(unique),
             "reviewed_contact_sheet_images":len(content),
             "weld_short_crop":{g:{"count":short[g],"total":n,"fraction":round(short[g]/n,5)} for g,n in totals.items()}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    folder=a.output.resolve()
    audit=read_json(a.source/"采集校验.json")
    result={"text":verify_text(folder),"vision":verify_vision(folder),
        "images":record_image_decisions(folder,audit),
        "knowledge_entries":sum(1 for _ in lines(folder/"knowledge"/"入库清单.jsonl"))}
    ready=folder/"audit"/"入库验收.json"
    if ready.exists():
        report=read_json(ready)
        result["knowledge_retrieval"]={"ready":report["states"].get("ready"),
            "exact_hits":sum(len(r["matched"])==1 for r in report["source_identifiers"].values()),
            "topic_searches_checked":len(report["topic_searches"]),
            "topic_searches_passed":sum(r["matched"] for r in report["topic_searches"].values()),
            "no_hit_check":report["unrelated_query"]["matched"]}
        assert result["knowledge_retrieval"]["ready"]==result["knowledge_entries"]
    dump(folder/"audit"/"训练包与全量审计验收.json",result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
