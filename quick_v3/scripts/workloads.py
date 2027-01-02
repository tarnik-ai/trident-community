"""Deterministic adaptation of llm_speedtest's six task libraries."""

from hashlib import sha256
import json
from random import Random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LIB = json.loads((ROOT / "datasets/workloads.json").read_bytes())
TASKS = {
    "general": "通用混合 · General / Essay",
    "code": "代码解码 · Code Decode",
    "structured": "结构化数据 · JSON",
    "prose": "散文与深度回答 · Prose & QA",
    "prefill_16k": "技术文档分析 · Technical Doc QA",
    "reasoning": "数理逻辑 · Math & Logic",
    "peak": "固定编程题 · Thinking Off",
}
TYPICAL = tuple(LIB["system"])
SIZES = {
    "short": "短提示",
    "1024": "1K",
    "32768": "32K",
    "65536": "64K",
    "100800": "98.44K",
    "131072": "128K",
    "262144": "256K",
    "524288": "512K",
    "1048576": "1M",
    "code": "固定编程题",
}


def plan(context, task, smoke=False):
    if smoke:
        yield "general", "short"
        return
    for name in TASKS if task == "all" else [task]:
        if name == "peak":
            yield name, "code"
            continue
        for size in SIZES:
            if size == "short" or (
                size.isdigit()
                and int(size) + (400 if size == "100800" else 0) <= context
            ):
                yield name, size


def messages(task, size, n):
    if task == "peak":
        return [{"role": "user", "content": (ROOT / "datasets/code.txt").read_text(encoding="utf-8")}]
    # Three reproducible variants, never seed the workload from wall time.
    variant = (n - 1) % 3
    pool = LIB["questions"][task]
    question = pool[(variant + list(SIZES).index(size)) % len(pool)]
    spec = LIB["lengths"][task][size][variant]
    rng = Random(f"quick-v3/{task}/{size}/{variant}")
    if task == "prefill_16k":
        sections = LIB["sections"]
        body = [f"[Benchmark Session ID: {size}-{variant}]"]
        for j in range(spec[0]):
            cycle, chapter = divmod(j, len(sections))
            header = (
                f"--- Module Cluster {cycle + 1}.{chapter + 1} ---\n" if cycle else ""
            )
            body.append(header + sections[chapter])
        if spec[1]:
            body.append(" ".join(rng.choices(LIB["words"]["general"], k=spec[1])))
        text = "\n\n".join(body) + question
    else:
        prefix = " ".join(rng.choices(LIB["words"][task], k=spec))
        text = (
            prefix + ("\n" if task == "general" else "\n\n") + question
            if prefix
            else question
        )
    return [
        {"role": "system", "content": LIB["system"][task]},
        {"role": "user", "content": text},
    ]


def digest(msgs):
    return sha256(
        json.dumps(
            msgs, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
