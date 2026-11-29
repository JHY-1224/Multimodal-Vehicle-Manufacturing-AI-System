"""Score the frozen retrieval questions on an isolated copy of the curated library."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient

from run_live import KB, ORIGIN, ROOT, checked

sys.path.insert(0, str(ROOT))
from assistant_app.backend.app import create_app
from assistant_app.backend.nev_connection import ALIYUN_SOURCE, aliyun_settings
from assistant_app.backend.settings import Settings

CASES = Path(__file__).with_name("retrieval_cases.json")
MANIFEST = ROOT / "data/automotive/curation-20261123-v1/knowledge/入库清单.jsonl"


def measure(client, name):
    suite = json.loads(CASES.read_text())
    manifest = [json.loads(line) for line in MANIFEST.read_text().splitlines() if line]
    claims = {item["id"]: item["sha256"] for item in manifest}
    expected_ids = {"nev-curation-evidence-20261123-v1-" + ident for ident in claims}
    base = next(row["id"] for row in checked(client.get(KB + "/bases")) if row["title"] == "整车制造图文知识库")
    records = checked(client.get(KB + "/records", params={"base_id": base, "page_size": 100}))
    ids = {json.loads(row["metadata"])["source_record"] for row in records["items"]}
    if ids != expected_ids or records["total"] != len(expected_ids):
        raise RuntimeError("冻结库的资料范围已变化，请使用原始 40 份资料的隔离快照")
    for row in records["items"]:
        source = json.loads(row["metadata"])["source_record"].rsplit("-", 1)[-1]
        original = client.get(KB + f"/records/{row['id']}/original")
        original.raise_for_status()
        if hashlib.sha256(original.content).hexdigest() != claims[source]:
            raise RuntimeError(f"资料 {source} 的原件与冻结清单不一致")
    client.headers["X-Knowledge-CSRF"] = checked(client.get(KB + "/me"))["csrf_token"]

    def lookup(query, expected):
        result = checked(client.post(KB + "/search", json={"base_ids":[base], "query":query, "limit":5}))
        actual = [row["metadata"]["source_record"].rsplit("-",1)[-1] for row in result["items"]]
        return {"query":query, "expected":expected, "actual":actual, "route":result["retrieval"],
                "warning":result["warning"],
                "similarities":[row.get("semantic_similarity") for row in result["items"]],
                "rank":next((i for i, ident in enumerate(actual,1) if ident in expected),None)}

    exact = [lookup(source, [source.rsplit("-",1)[-1]]) for source in sorted(expected_ids)]
    positive = [lookup(query, expected) for query, expected in suite["positive"]]
    negative = [lookup(query, []) for query in suite["negative"]]
    return {"mode":name, "exact_top1":sum(case["rank"] == 1 for case in exact), "exact_total":len(exact),
            "topic_top1":sum(case["rank"] == 1 for case in positive),
            "topic_top5":sum(case["rank"] is not None for case in positive), "topic_total":len(positive),
            "negative_empty":sum(not case["actual"] for case in negative), "negative_total":len(negative),
            "exact":exact, "positive":positive, "negative":negative}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path, help="isolated, restored runtime under reports/")
    parser.add_argument("output", type=Path)
    parser.add_argument("--hybrid", action="store_true", help="also query the configured Bailian embedding endpoint")
    parser.add_argument("--baseline", type=Path, help="fail on lower scores against a previous report")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    database = runtime / "knowledge/knowledge.sqlite3"
    if (not runtime.is_relative_to(ROOT / "reports") or not database.is_file()
            or not (runtime / "knowledge/processing.pause").is_file()):
        parser.error("请使用 reports/ 下已恢复且后台处理暂停的隔离库")
    configurations = [("lexical", Settings(_env_file=None, industry_policy="automotive", port=5302,
                                            public_origin=ORIGIN, data_dir=runtime))]
    if args.hybrid:
        settings = aliyun_settings(Path(ALIYUN_SOURCE.read_text().strip()))
        configurations.append(("hybrid", settings.model_copy(update={"data_dir":runtime})))
    baseline = {row["mode"]: row for row in json.loads(args.baseline.read_text())} if args.baseline else {}
    with args.output.open("x") as output:
        results = []
        for mode, settings in configurations:
            with TestClient(create_app(settings), base_url=ORIGIN, headers={"Origin":ORIGIN}) as client:
                results.append(measure(client, mode))
        json.dump(results, output, ensure_ascii=False, indent=2)
        output.write("\n")
    failures = []
    for result in results:
        print({key:value for key,value in result.items() if key not in ("exact","positive","negative")})
        if any(case["warning"] for section in ("exact","positive","negative") for case in result[section]):
            failures.append(f"{result['mode']} 检索有降级，详见报告")
        if args.baseline:
            reference = baseline.get(result["mode"])
            if not reference or any(result[key] != reference[key] for key in ("exact_total","topic_total","negative_total")):
                failures.append(f"{result['mode']} 缺少同口径基线")
            elif any(result[key] < reference[key] for key in ("exact_top1","topic_top1","topic_top5","negative_empty")):
                failures.append(f"{result['mode']} 命中或留空结果退化")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
