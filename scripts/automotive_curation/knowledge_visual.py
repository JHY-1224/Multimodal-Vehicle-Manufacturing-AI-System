"""生成保留原像素的本地 PDF 证据卡，配入可离线检索的文字层。"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from build import OPENZDM, REVIEW, image_blob, lines, read_json, references, tsv
from scan import filehash, jsonl

def write_card(path, title, entries):
    font="CuratedUnicode"
    pdf=Canvas(str(path),pagesize=(595,842),pageCompression=1,invariant=1)
    pdf.setTitle(title)
    pdf.setAuthor("整车制造工艺资料整理")
    pdf.setFillColor(HexColor("#15364a"))
    pdf.setFont(font,21)
    pdf.drawString(37,786,title)
    pdf.setFont(font,11)
    pdf.drawString(37,745,"原始灰度焊缝像素，图像源自主数据归档。")
    for index,(item,observation,blob) in enumerate(entries):
        y=660-index*195
        pdf.setFont(font,12)
        pdf.drawString(37,y+40,f"图 {index+1}   来源标签 {item['label'][1]}（发布方外观标注）")
        factor=min(505/item["width"],58/item["height"])
        pdf.drawImage(ImageReader(BytesIO(blob)),37,y-36,
                      width=item["width"]*factor,height=item["height"]*factor)
        pdf.drawString(37,y-61,observation)
        pdf.setFont(font,9)
        pdf.drawString(37,y-81,item["member"])
    pdf.setFont(font,11)
    pdf.drawString(37,230,"证据边界：仅描述可见的表面外观，不能用于包级检测或质量放行。")
    pdf.drawString(37,205,"出处：OPENZDM 2024 v1，CC BY 4.0，图像未修改，正文为自撰。")
    pdf.setFont("Helvetica",11)
    url="https://zenodo.org/records/14025630"
    pdf.drawString(37,181,url)
    pdf.linkURL(url,(37,177,250,193),relative=0)
    pdf.save()
    reader=PdfReader(path)
    extracted=reader.pages[0].extract_text()
    assert title in extracted and "证据边界" in extracted and len(reader.pages[0].images)==2
    for raw_page,(item,_,original) in zip(reader.pages[0].images,entries,strict=True):
        from PIL import Image
        with Image.open(BytesIO(original)) as raw_image, Image.open(BytesIO(raw_page.data)) as embedded:
            assert raw_image.size==embedded.size
            assert raw_image.convert("RGB").tobytes()==embedded.convert("RGB").tobytes()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--figures", type=Path, default=REVIEW/"private_knowledge_figures.json",
                   help="私有图文卡的观察记录 JSON")
    p.add_argument("--font",default="/System/Library/Fonts/Supplemental/Arial Unicode.ttf")
    a=p.parse_args()
    figures=read_json(a.figures)
    pdfmetrics.registerFont(TTFont("CuratedUnicode",a.font))
    raw,out=a.source.resolve(),a.out.resolve()
    ledger=OrderedDict((entry["id"],entry) for entry in lines(out/"knowledge"/"入库清单.jsonl")
                       if entry.get("type")!="kb_visual_reference")
    registry=read_json(out/"audit"/"来源登记.json")
    cards={row["id"]:row|{"locators":[],"pages":[]} for row in tsv("evidence.tsv") if row["id"]=="BA05"}
    reference=references("BA05",cards,registry)
    media={r["id"]:r for r in lines(out/"work"/"images"/"candidates-openzdm-weld-1.jsonl")}
    binding=read_json(REVIEW/"review_inputs.json")["kb_image_bindings"]
    separated={r["id"] for filename in ("train.metadata.jsonl","上游留出核查.jsonl")
               for r in lines(out/"vision"/filename)}
    root=out/"knowledge"/"cards"
    archive=next(iter(media.values()))["archive"]
    with ZipFile(raw/archive) as pack:
        for ident,(heading,review) in figures.items():
            bundle=[]
            for short,obs in review:
                name=f"{OPENZDM}-{short}"
                assert name not in separated
                item=media[name]
                if item["sha256"]!=binding[name]:
                    raise ValueError(f"图文卡审阅原图哈希不同: {name}")
                assert item["label"][0]=="train" and item["width"]>=180
                bundle.append((item,obs,image_blob(raw,item,pack)))
            path=root/f"{ident} {heading}.pdf"
            write_card(path,heading,bundle)
            ledger[ident]={"id":ident,"file":str(path.relative_to(out)),"title":heading,
                               "sha256":filehash(path),"stage":"电池焊缝","references":reference,
                               "source_link":reference[0]["source_url"],"type":"kb_visual_reference",
                               "technical_fact_approved":False,"allow_public_redistribution":False,
                               "source_assets":[{"id":r["id"],"archive_member":r["member"],"sha256":r["sha256"]}
                                                for r,_,_ in bundle]}
    jsonl(out/"knowledge"/"入库清单.jsonl",ledger.values())
    print("图文资料卡",len(figures),"真实焊缝配图",sum(len(v) for _,v in figures.values()))


if __name__=="__main__":
    main()
