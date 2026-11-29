"""Validate a synthetic image batch on an isolated runtime and keep its receipts."""
import argparse
from collections import Counter
import hashlib
from io import BytesIO
import json
from pathlib import Path
import time

import httpx
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from run_lifecycle import API, KB, ORIGIN, ROOT, aliyun_settings, ALIYUN_SOURCE, checked, create_app, upload
from assistant_app.backend.settings import Settings
from assistant_app.tests.test_assistant import FakeModels


def fixture(number):
    size = (1680, 960) if number % 20 == 0 else (620, 380)
    picture = Image.new("RGB", size, (210, 216, 215))
    draw = ImageDraw.Draw(picture)
    color = (number % 180, (number * 17) % 180, (number * 47) % 180)
    draw.rectangle((60, 80, size[0] - 60, size[1] - 80), outline=color, width=8)
    draw.line((110, size[1] // 2, size[0] - 115, size[1] // 2), fill=color, width=12)
    draw.text((76, 26), f"SYNTHETIC QA-{number:04d}", fill="black", font_size=32)
    stream = BytesIO()
    picture.save(stream, format="PNG")
    return stream.getvalue()


def mock_embedding(request):
    vector = [1.0] + [0.0] * 255
    return httpx.Response(200, json={"output":{"embeddings":[{"index":0,"embedding":vector}]}})


def run(client, app, count, timeout, result):
    started = time.monotonic()
    client.headers["X-Knowledge-CSRF"] = checked(client.get(KB + "/me"))["csrf_token"]
    base = checked(client.get(KB + "/bases"))[0]["id"]
    batch_data = {"base_id":base, "title":"合成图片容量验收", "request_key":"qa-image-batch-20261124"}
    batch = checked(client.post(KB + "/batches", json=batch_data))["id"]

    def submit(number):
        image = fixture(number)
        source = f"QA-IMG-{number:04d}"
        ack = upload(client, batch, source, source + ".png", image, source)
        return {"source":source,"sha256":hashlib.sha256(image).hexdigest(),**ack}

    receipts = result["receipts"]
    receipts.extend(submit(number) for number in range(1, count + 1))
    result["upload_seconds"] = round(time.monotonic() - started, 2)
    assert len({entry["id"] for entry in receipts}) == count
    assert client.post(KB + "/batches", json=batch_data).json()["id"] == batch
    repeats = [submit(number) for number in range(1, count + 1)]
    assert all(new["deduplicated"] and new["id"] == old["id"] for new, old in zip(repeats, receipts, strict=True))
    result["duplicate_replays"] = len(repeats)
    deadline = time.monotonic() + timeout
    while True:
        rows = []
        for page in range(1, (count + 99) // 100 + 1):
            payload = checked(client.get(KB + "/records", params={
                "base_id":base, "batch_id":batch, "page":page, "page_size":100,
            }))
            assert payload["total"] == count
            rows.extend(payload["items"])
        result["reading_states"] = dict(Counter(row["state"] for row in rows))
        result["semantic_states"] = dict(Counter(row["semantic_state"] for row in rows))
        result["attention"] = [{"filename":row["filename"],"state":row["state"],
                                "semantic":row["semantic_state"],"detail":row["detail"]}
                               for row in rows if row["state"] not in ("queued","parsing","analyzing","ready")
                               or row["semantic_state"] in ("unknown","failed","awaiting_budget")]
        if all(row["state"] == "ready" and row["semantic_state"] in ("ready", "partial") for row in rows):
            break
        if time.monotonic() >= deadline or all(row["state"] not in ("queued","parsing","analyzing")
                and row["semantic_state"] not in ("queued","indexing") for row in rows):
            raise RuntimeError("批次未达到全部识读与语义就绪，逐项状态已保存")
        time.sleep(1)
    result["ready_seconds"] = round(time.monotonic() - started, 2)
    for item in receipts:
        raw = client.get(KB + f"/records/{item['id']}/original")
        raw.raise_for_status()
        assert hashlib.sha256(raw.content).hexdigest() == item["sha256"]
    result["verified_originals"] = count
    result["vision_calls"] = app.state.knowledge.one("SELECT count(*) AS n FROM calls WHERE state='completed'")["n"]
    result["embedding_calls"] = app.state.knowledge.one(
        "SELECT count(*) AS n FROM embedding_calls WHERE state='completed'")["n"]
    result["vector_counts"] = {row["kind"]:row["n"] for row in app.state.knowledge.rows(
        "SELECT kind,count(*) AS n FROM semantic_vectors GROUP BY kind")}
    assert result["vector_counts"].get("image",0) >= count
    client.headers["X-CSRF-Token"] = checked(client.post(API + "/session"))["csrf_token"]
    for number in {1, count // 2 or 1, count}:
        item = receipts[number - 1]
        matches = checked(client.post(KB + "/search", json={"base_ids":[base],"query":item["source"]}))
        assert matches["retrieval"] == "source_identifier_exact" and matches["items"][0]["record_id"] == item["id"]
    result["source_identifier_samples"] = len({1, count // 2 or 1, count})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--live", action="store_true", help="use Bailian with synthetic images, at most 8")
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()
    folder = args.output.resolve()
    if (folder.exists() or not folder.is_relative_to(ROOT / "reports")
            or not 1 <= args.count <= (8 if args.live else 200) or args.timeout < 1):
        parser.error("使用 reports/ 下的新目录；模拟 1–200 张，真实云调用 1–8 张")
    folder.mkdir(parents=True, mode=0o700)
    result = {"fixture_only":True,"provider":"Bailian" if args.live else "mock","count":args.count,"receipts":[]}
    runtime = folder / "runtime"
    if args.live:
        settings = aliyun_settings(Path(ALIYUN_SOURCE.read_text().strip())).model_copy(update={"data_dir":runtime})
        app = create_app(settings)
    else:
        settings = Settings(_env_file=None, data_dir=runtime, public_origin=ORIGIN, port=5302,
                            knowledge_allow_cloud=True, knowledge_embedding_model="qwen3-vl-embedding",
                            vision_api_key="test-fixture-key",
                            vision_model_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                            model_hosts="dashscope.aliyuncs.com")
        app = create_app(settings, FakeModels())
    try:
        with TestClient(app, base_url=ORIGIN, headers={"Origin":ORIGIN}) as client:
            if not args.live:
                embeddings = app.state.knowledge_embeddings
                client.portal.call(embeddings.http.aclose)
                embeddings.http = httpx.AsyncClient(transport=httpx.MockTransport(mock_embedding))
            run(client, app, args.count, args.timeout, result)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k:v for k,v in result.items() if k != "receipts"}, ensure_ascii=False), flush=True)
    if "error" in result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
