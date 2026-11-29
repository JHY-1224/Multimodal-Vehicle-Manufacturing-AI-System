"""从冻结的审阅决定生成图文微调开发包、知识库卡片和全量留痕。"""
from __future__ import annotations

import argparse
import csv
import io
from collections import Counter
from pathlib import Path
import json
import re
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont

from scan import dump, filehash, jsonl, sha

REVIEW = Path(__file__).resolve().parent
OPENZDM = "openzdm-weld-1"
TRAIN_POLICY = "面向整车制造工艺资料，区分来源事实、可见现象和待核判断。缺少工位、版本、测量或放行证据时说明缺项。"
EXPIRES = "开发数据；工艺专家复核待完成"
SOURCES = {
    OPENZDM: ("OPENZDM 电动车电池焊缝外观 v1", "https://zenodo.org/records/14025630",
              "CC BY 4.0", "OPENZDM"),
    "autovi-1.0.0": ("AutoVI 雷诺产线视觉", "https://zenodo.org/records/10459003",
                     "CC BY-NC-SA 4.0", "Carvalho, Lafou, Durupt, Leblanc, Grandvalet"),
    "carpaint-pmd": ("CarPaint-PMD 漆面研究公开样图", "https://github.com/jessieorbit/CarPaint-PMD-Dataset/tree/2f2f80cdd10fd5e77fc25376c32162d0c052cecb",
                     "CC BY-NC 4.0", "jessieorbit 仓库发布者"),
    "painted-metal-1": ("Chapas metalicas - Defeitos na Pintura", "https://data.mendeley.com/datasets/446vz2thw3/1",
                         "CC BY 4.0", "Josimar Hendrio"),
    "xiaomi-factory": ("小米汽车工厂", "https://www.xiaomiauto.com/global/factory",
                       "官网素材训练许可待核", "小米汽车"),
    "polito-rsw": ("Politecnico di Torino 汽车车身点焊", "https://github.com/smartdatapolito/resistance_spot_welding_dataset",
                   "CC BY-NC 4.0", "Politecnico di Torino research team"),
    "uaq-rsw": ("UAQ 点焊数据 v3", "https://data.mendeley.com/datasets/rwh8kjzdch/3",
                "CC BY 4.0", "发布方见源站"),
}
# 连续工艺案例、同一文档和同一次拍摄按来源族处理。
FAMILIES = {"mee-hj1181-2021":"mee-auto-coating", "mee-hj1097-2020":"mee-auto-coating",
            "epa-ap42-automotive-coating":"epa-assembly",
            # CTG 和 AP-42 都来自 EPA，但内容不同。两者仍按同一机构族处理，CTG 问题另作挑战题。
            "epa-assembly-coatings-ctg":"epa-assembly"}
IMAGE_REASONS = {
    "autovi-1.0.0":"实拍高度相关，异常刻意制造且非商用许可，原图保留为研究参考",
    "carpaint-pmd":"漆面高度相关，非商用许可且不同视图来自同一样本，原图留本地研究",
    "painted-metal-1":"许可明确但没有整车车身、油漆层或工位来源证明，排除垂直主集",
    "xiaomi-factory":"OEM 工位场景，仅自撰观察入库，原照片训练许可待核；厂区航拍只作背景",
}
PDF_DECISIONS = {
    "tianjin-vehicle-eia":"留工序与车间功能；项目设备数、环评预测及附件原存档",
    "sse-jac-production":"留新能源路线、总装合流与生产物流；募集财务和企业治理不入库",
    "epa-assembly-coatings-ctg":"留车身涂层及 VOC 边界；历史统计、建议值与地方规则不推给现厂",
    "byd-sustainability":"留制造质量范围；ESG 绩效、治理与采购声明不作工位证据",
    "ornl-electric-drive-trends":"留电驱系统区分；实验拓扑、器件和示例值不作工艺窗口",
    "nist-manufacturing-metrology":"留设计及测量数据关联；其余论文按会议原件保存",
    "doe-nissan-ea-1678":"留制造流程、EV 改造与路试依据；项目年代及现状不可外推",
    "doe-rivian-ea-2251":"留拟建车间与工段分工；规划进度、排放承诺和预测不认作现状",
    "doe-ultium":"留电芯制造层级；项目环评与超限解析页保留原件",
    "argonne-batpac-v5":"留电芯、模组、Pack 区分；所有产能、设备和工况示值归成本模型",
    "epa-ap42-automotive-coating":"留历史流程和层系功能；不搬历史排放因子、面漆用量与示例速度",
    "mee-hj1181-2021":"留工序、产污节点及体系；工艺条件和指标须按文件适用性另行核实",
    "mee-hj1097-2020":"留工序核算边界；不把表行复制为现场排放或质量阈值",
    "autosteel-stamping-manual":"留回弹、侧壁卷曲和试模核对；材料专用值与经验数字不泛化",
    "nist-digital-thread":"留设备数据语义、访问条件和跨域关联；不声称整车系统采用该标准",
    "toyota-plant-guide":"扫描工序图和检验页目视核证；图册速度、宣传图片及人数不入训练",
    "axalta-paint-defects":"留外观术语与修补场景边界；工艺配方及修补建议不进量产 SOP",
    "bmw-parsdorf":"留试制电芯关键阶段；其余环境声明、特定材料统计及许可工况不入训练",
    "tesla-shanghai-pack":"留第 16 页产线公开图观察；财报数字、宣传图像以及未经图证推断排除",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lines(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def tsv(name):
    with (REVIEW/name).open(encoding="utf-8",newline="") as stream:
        yield from csv.DictReader(stream,delimiter="\t")


def normalize(value):
    return re.sub(r"[^\w]", "", value.casefold())


def verify_pinned_inputs(raw):
    reference=read_json(REVIEW/"review_inputs.json")
    for name,digest in reference["source_files"].items():
        path=(raw/name).resolve()
        if not path.is_relative_to(raw) or filehash(path)!=digest:
            raise ValueError(f"原件与本版审阅依据不一致: {name}")
    return reference


def legacy_rows(raw):
    directory = raw / "local-reference"
    return zip(lines(directory / "汽车制造.chatml.jsonl"),
               lines(directory / "汽车制造.provenance.jsonl"), strict=True)


def source_registry(audit, raw):
    records={}
    for item in audit["pdfs"]["files"]:
        key=item["id"]
        records[key] = {"id":key, "title":item["title"], "source_url":item["source_url"],
                        "rights":"原件公开查阅；训练仅用独立自撰工艺问答，原页和原图不进入训练",
                        "publisher":item["publisher"],"source_sha256":filehash(raw/item["file"]),
                        "original_file":item["file"],"pdf_pages":item["pages"],"language":item["language"],
                        "family_id":FAMILIES.get(key,key),"decision":PDF_DECISIONS[key]}
    for key,(title,url,rights,publisher) in SOURCES.items():
        records[key]={"id":key,"title":title,"source_url":url,"rights":rights,"publisher":publisher,
                      "family_id":FAMILIES.get(key,key),"decision":IMAGE_REASONS.get(key,"按技术对象与来源权限限制用途")}
    for src in audit["images"]["sources"]:
        if src["id"] not in records:
            continue
        files=[item["file"] for item in src.get("archives",[])]
        files.extend("raw/"+i["file"] for i in src.get("assets",[]) if i["status"]=="downloaded")
        records[src["id"]]["source_files"]=[{"file":name,"sha256":filehash(raw/name)} for name in files]
    selected = {int(row["source"].removeprefix("legacy-")) for row in tsv("evidence.tsv")
                if row["source"].startswith("legacy-")}
    for index,(sample,meta) in enumerate(legacy_rows(raw),1):
        if index not in selected:
            continue
        answer = next(m["content"] for m in sample["messages"] if m["role"] == "assistant")
        assert sha(answer.encode()) == meta["answer_sha256"]
        key = f"legacy-{index:03}"
        records[key]={"id":key,"title":meta["title"],"source_url":meta["source_url"],
          "publisher":meta["publisher"],"rights":meta["license_status"],"family_id":meta["family_id"],
          "legacy_excerpt_sha256":meta["answer_sha256"],"legacy_id":meta["id"],"legacy_section":meta["section"],
          "source_sha256":meta["source_sha256"],"local_excerpt_file":"local-reference/汽车制造.chatml.jsonl",
          "archive_original_available":False,"decision":"原摘录沿用 review_only，自撰工艺解释带原始证据定位"}
    return records


def references(ids, cards, registry):
    refs=[]
    for ident in ids.split(","):
        card=cards[ident]
        ref=registry[card["source"]]
        refs.append({"evidence_id":ident,"source_id":card["source"],"source_url":ref["source_url"],
                     "title":ref["title"],"publisher":ref["publisher"],"source_rights":ref["rights"],
                     "family_id":ref["family_id"],"page":card["pages"],"locators":card["locators"],
                     "source_sha256":ref.get("source_sha256"), "original_file":ref.get("original_file"),
                     "archive_original_available":ref.get("archive_original_available"),
                     "local_excerpt_file":ref.get("local_excerpt_file"),
                     "source_files":ref.get("source_files",[])})
    return refs


def prepare_evidence(work, out, registry):
    pdfs={key:list(lines(work/"pdf"/f"{key}.jsonl")) for key,src in registry.items() if src.get("pdf_pages")}
    cards={}
    selected={}
    for card in tsv("evidence.tsv"):
        key = card["source"]
        card["pages"] = [int(x) for x in card["pages"].split(",") if x]
        card["locators"]=[]
        for page in card["pages"]:
            found=pdfs[key][page-1]
            assert found["pdf_page"]==page and not found["error"]
            selected.setdefault((key,page),[]).append(card["id"])
            card["locators"].append({"pdf_page":page,"extraction_sha256":found["text_sha256"],
                                     "mode":"视觉页证据" if not found["text_layer"] else "文本页证据"})
        ref=registry[key]
        if ref.get("legacy_id"):
            card["locators"].append({"legacy_id":ref["legacy_id"],"section":ref["legacy_section"],
                                      "answer_sha256":ref["legacy_excerpt_sha256"]})
        assert card["id"] not in cards
        cards[card["id"]]=card
    rows=[]
    for key, pages in pdfs.items():
        for page in pages:
            ident=(key,page["pdf_page"])
            matches=selected.get(ident,[])
            if matches:
                decision="reviewed_evidence"
                reason="用于人工编写资料卡；仅限证据字段及适用条件"
            elif page["error"]:
                decision="parse_error"
                reason="解析失败留原件；没有入选"
                if key=="doe-ultium" and page["pdf_page"]==182:
                    reason="文本流超限；复核原图为厂区景观与回收点布置附件，未作为工位知识"
            elif not page["text_layer"]:
                decision="needs_visual_or_short"
                reason="扫描页、空白或文字不足；未作为本批证据"
            else:
                decision="context_screened"
                reason=registry[key]["decision"]
            rows.append({k:v for k,v in page.items() if k!="text"}|{"decision":decision,"evidence_ids":matches,"reason":reason})
    jsonl(out/"audit"/"PDF页级决策.jsonl",rows)
    return cards,pdfs


def check_copy(text, refs, pdfs):
    candidate=normalize(text)
    for ref in refs:
        for i in ref["page"]:
            original=normalize(pdfs[ref["source_id"]][i-1]["text"])
            for start in range(len(candidate)-23):
                if candidate[start:start+24] in original:
                    raise ValueError("Copied source phrase requires review: "+candidate[start:start+24])


def build_text(out,cards,registry,pdfs):
    content={x:[] for x in ("train","validation","test")}
    provenance={x:[] for x in content}
    reserve=[]
    groups={}
    questions=set()
    for row in tsv("text_qa.tsv"):
        refs=references(row["evidence"],cards,registry)
        split=row["split"]
        assert row["question"] not in questions
        questions.add(row["question"])
        check_copy(row["answer"],refs,pdfs)
        families={r["family_id"] for r in refs}
        # Same institution and overlapping topic are held conservatively aside.
        if split=="test" and families & groups.keys():
            reserve.append({**row,"references":refs,"reason":"机构来源族与开发训练集重合"})
            continue
        for family in families:
            assert groups.setdefault(family,split)==split,(row["id"],family)
        msg={"messages":[{"role":"system","content":TRAIN_POLICY},{"role":"user","content":row["question"]},
                         {"role":"assistant","content":row["answer"]}]}
        content[split].append(msg)
        stage=list(dict.fromkeys(cards[s]["stage"] for s in row["evidence"].split(",")))
        provenance[split].append({"id":row["id"],"dataset_industry":"整车制造工艺","domain":"automotive",
            "subtopic":stage,"language":"zh","split":split,"source_groups":sorted(families),
            "references":refs,"answer_sha256":sha(row["answer"].encode()),
            "task_type":"original_technical_qa","verbatim_source_excerpt":False,
            "allow_training":split=="train","approval_scope":"developer_only","expert_reviewed":False,
            "review_status":EXPIRES})
    for split,rows in content.items():
        jsonl(out/"text"/f"{split}.chatml.jsonl", rows)
        jsonl(out/"text"/f"{split}.provenance.jsonl",provenance[split])
    # The native text trainer reads these filenames; keep byte-identical copies.
    for split in content:
        canonical=out/"text"/f"{split}.chatml.jsonl"
        model_input=out/"text"/f"{split}.messages.jsonl"
        model_input.write_bytes(canonical.read_bytes())
    train=out/"text"/"train.messages.jsonl"
    dump(out/"text"/"dataset-manifest.json",{"train_sha256":filehash(train),"train_rows":len(content["train"]),
         "validation_rows":len(content["validation"]),"test_rows":len(content["test"]),
         "dataset_name":"整车制造工艺精选首批","expert_reviewed":False,
         "approval_scope":"developer_only","documented_task":"original_technical_qa"})
    jsonl(out/"audit"/"文本来源族保留题.jsonl",reserve)
    return {k:len(v) for k,v in content.items()},len(reserve)


def image_blob(raw,item,pack):
    if item["archive"]:
        blob=pack.read(item["member"])
    else:
        blob=(raw/item["member"]).read_bytes()
    assert sha(blob)==item["sha256"]
    return blob


def draw_diagram(row,filename,font):
    width,height=1390,455
    img=Image.new("RGB",(width,height),"white")
    draw=ImageDraw.Draw(img)
    heading=ImageFont.truetype(font,42)
    labels=ImageFont.truetype(font,29)
    small=ImageFont.truetype(font,24)
    ink="#192b3d"; teal="#126268"
    draw.text((46,51), row["title"],font=heading,fill=ink)
    draw.text((47,120),"教学示意 · 步骤和资料关系",font=small,fill=teal)
    nodes=row["steps"].split(">")
    for i,node in enumerate(nodes):
        x=48+i*260
        draw.rectangle((x,211,x+227,321),outline=teal,width=4,fill="#edf6f5")
        for j,v in enumerate(node.split("｜")):
            draw.text((x+113,266+32*j),v,font=labels,anchor="mm",fill=ink)
        if i+1<len(nodes):
            draw.line((x+230,266,x+250,266),fill=teal,width=4)
            draw.polygon([(x+259,266),(x+249,259),(x+249,273)],fill=teal)
    draw.text((46,385),"现场操作与判定需查车型、工位和生效文件。",font=small,fill=ink)
    img.save(filename,format="PNG")


def build_vision(raw,work,out,cards,registry,font):
    directory=out/"vision"
    image_dir=directory/"images"
    image_dir.mkdir(exist_ok=True)
    candidates=list(lines(work/"images"/"candidates.jsonl"))
    reviews={f"{OPENZDM}-{r['index']}":r for r in tsv("weld_review.tsv")}
    manifests={"train":[], "heldout":[]}
    counts=Counter()
    note_by_id={x["id"]:x for x in candidates}
    ref=references("BA05",cards,registry)[0]
    names=set()
    for ident,note in reviews.items():
        assert ident in note_by_id
        names.add(note_by_id[ident]["archive"])
    assert len(names)==1
    with ZipFile(raw/next(iter(names))) as pack:
        for item in candidates:
            if item["id"] not in reviews:
                continue
            note=reviews[item["id"]]
            upstream,label=item["label"]
            if note["expected_sha256"]!=item["sha256"]:
                raise ValueError(f"目视审阅已绑定其他原图: {item['id']}")
            assert item["width"]>=180 and not item["duplicates_against_all_weld_images"]
            assert (upstream=="train") == (note["use"]=="train")
            val=(note["use"],upstream,label)
            counts[val]+=1
            ident=item["id"]
            path=image_dir/(item["sha256"]+".png")
            path.write_bytes(image_blob(raw,item,pack))
            question = "请描述局部灰度图中可见的电池焊道，说明这类图可以支持什么外观判断，以及还缺哪些证据。"
            answer = note["observation"]+" 本图支持可见外观记录。焊缝内部质量、强度、气密和放行状态需要独立检测或现场记录。"
            split={"train":"train","val":"validation","test":"test"}[upstream]
            row={"id":ident,"file_name":str(path.relative_to(directory)),
                 "images":[{"path":str(path.relative_to(directory)),"sha256":item["sha256"]}],
                 "question":question,"answer":answer,"expert_reviewed":False,"split":split,
                 "source_group":"openzdm-v1-upstream-"+upstream,"source_family":OPENZDM,
                 "source_url":ref["source_url"],"references":[ref],"upstream_label":label,
                 "archive":item["archive"],"archive_member":item["member"],"license":"CC BY 4.0",
                 "attribution":"OPENZDM, dataset v1, DOI 10.5281/zenodo.14025630；原图未改，中文证据问答为自撰。",
                 "allow_training":upstream=="train","benchmark_independent":False,
                 "evidence_scope":"实际灰度外观，不作具体缺陷金标或电池包放行"}
            manifests[note["use"]].append(row)
    for row in tsv("diagrams.tsv"):
        path=image_dir/(row["id"]+".png")
        draw_diagram(row,path,font)
        refs=references(row["evidence"],cards,registry)
        manifests["train"].append({"id":row["id"],"file_name":str(path.relative_to(directory)),
             "images":[{"path":str(path.relative_to(directory)),"sha256":filehash(path)}],
             "question":row["question"],"answer":row["answer"],"expert_reviewed":False,"split":"train",
             "source_group":"nev-original-training-diagrams","source_family":"nev-original-training-diagrams",
             "source_url":refs[0]["source_url"],"references":refs,"allow_training":True,
             "license":"项目自制教学图，引用公开工序事实，无第三方原图像素",
             "evidence_scope":"原创教学流程图，非量产视觉样本","benchmark_independent":False})
    jsonl(directory/"train.metadata.jsonl",manifests["train"])
    jsonl(directory/"上游留出核查.jsonl",manifests["heldout"])
    image_audit=[]
    for row in candidates:
        key=row["source"]
        item=reviews.get(row["id"])
        if item:
            decision="training_development" if item["use"]=="train" else "upstream_holdout_internal"
            reason="图像人工目视复核确认可描述；原标签只作来源元数据"
        elif key!=OPENZDM:
            decision="source_card_only" if key!="painted-metal-1" else "out_of_domain"
            reason=IMAGE_REASONS[key]
        elif row["width"]<180:
            decision="confounding_crop"
            reason="短裁图明显偏 OK 且跨划分外观相似，主集排除"
        else:
            decision="researched_reserve"
            reason="样本覆盖与近重复风险控制；留上游原包，不添加缺陷事实"
        image_audit.append({**row,"decision":decision,"reason":reason,"observation":item["observation"] if item else None})
    jsonl(out/"audit"/"图片候选审阅.jsonl",image_audit)
    return {k:len(v) for k,v in manifests.items()}, {"/".join(k):v for k,v in counts.items()}, len(candidates)


def build_kb(out,cards,registry):
    entries=[]
    for item in cards.values():
        ref=references(item["id"],cards,registry)[0]
        suffix = "#page="+str(ref["page"][0]) if ref["page"] else ""
        citation=ref["source_url"]+suffix
        location="PDF页码 "+ "、".join(map(str,ref["page"])) if ref["page"] else "发布者页面与已核原始包"
        message="\n".join([item["heading"],"整车制造工艺 / "+item["stage"],"",
            item["use_summary"],"", "适用边界 "+item["boundary"],"",
            "资料编号 "+item["id"], "来源 "+ref["title"], location, "公开来源 "+citation,
            "类型 自撰来源卡；可查证的参考资料，现场工艺与判定须查批准文件。",""])
        relative=f"knowledge/cards/{item['id']} {item['heading']}.txt"
        path=out/relative
        path.write_text(message,encoding="utf-8")
        entries.append({"id":item["id"],"file":relative,"sha256":filehash(path),"title":item["heading"],
                        "stage":item["stage"],"references":[ref],"source_link":citation,
                        "type":"local_readonly_reference","technical_fact_approved":False,
                        "allow_public_redistribution":False})
    jsonl(out/"knowledge"/"入库清单.jsonl",entries)
    return len(entries)


def audit_old(raw,out,cards):
    records=[]
    for index,(text,meta) in enumerate(legacy_rows(raw),1):
        body=next(m["content"] for m in text["messages"] if m["role"]=="assistant")
        assert sha(body.encode())==meta["answer_sha256"]
        links=[x["id"] for x in cards.values() if x["source"] in {
            f"legacy-{index:03}",
            "autosteel-stamping-manual" if meta["publisher"]=="WorldAutoSteel / AHSS Insights" else "",
            "mee-hj1181-2021" if "W020210809525125179644" in meta["source_url"] else "",
            "mee-hj1097-2020" if "W020200213574302008065" in meta["source_url"] else ""}]
        reason={"vendor_manual":"汽车售后维修手册与量产制造场景不同",
                "research_methods":"研究条件、设备和试样不可转为普适现场记录",
                "process_environment":"来源与本批文件有重合；可引用新资料卡且避免重复导入",
                "production_process":"成形基础条目保留既有研究来源与许可；本批引用回弹专题来源卡"}
        records.append({"id":meta["id"],"title":meta["title"],"source_url":meta["source_url"],
            "answer_sha256":meta["answer_sha256"],"original_tier":meta["tier"],"original_split":meta["split"],
            "original_license_status":meta["license_status"],"allow_training":False,
            "review_decision":"retained_legacy_reference","related_new_evidence":links,
            "why":reason.get(meta["subtopic"],"保留原审阅决定")})
    jsonl(out/"audit"/"旧文本逐条回查.jsonl",records)
    return len(records)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--font",default="/System/Library/Fonts/Hiragino Sans GB.ttc")
    args=p.parse_args()
    raw,out=args.source.resolve(),args.out.resolve()
    if raw==out or out.is_relative_to(raw):
        p.error("请选择独立输出目录，不覆盖原始资料")
    for name in ["audit","text","vision","knowledge/cards"]:
        (out/name).mkdir(parents=True,exist_ok=True)
    verify_pinned_inputs(raw)
    audit=read_json(raw/"采集校验.json")
    registry=source_registry(audit,raw)
    dump(out/"audit"/"来源登记.json",registry)
    cards,pdfs=prepare_evidence(out/"work",out,registry)
    text_counts,reserve=build_text(out,cards,registry,pdfs)
    image_counts,image_groups,visual_reviewed=build_vision(raw,out/"work",out,cards,registry,args.font)
    kb_count=build_kb(out,cards,registry)
    old_count=audit_old(raw,out,cards)
    pages=list(lines(out/"audit"/"PDF页级决策.jsonl"))
    summary={"input_pdf_documents":len(pdfs),"input_pdf_pages":len(pages),
             "input_unique_raw_images":audit["images"]["unique_image_count"],
             "page_decisions":dict(Counter(p["decision"] for p in pages)),
             "text":text_counts,"text_source_overlap_reserved":reserve,"vision":image_counts,
             "openzdm_image_groups":image_groups,"visually_inspected_images":visual_reviewed,
             "knowledge_cards":kb_count,"legacy_text_checked":old_count,
             "raw_collection_sha256":filehash(raw/"采集校验.json"),
             "training_executed":False,"expert_reviewed":False}
    dump(out/"筛选摘要.json",summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
