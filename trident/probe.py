"""Collect shareable inference settings and, for local endpoints, local hardware."""

import ctypes
import http.client
import ipaddress
import json
import math
import os
import re
import shlex
import socket
import stat
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .messages import loads as strict_json

ROOT = Path(os.getenv("TRIDENT_RUNS", "runs"))


def endpoint(url):
    """Validate a user-supplied API base URL and strip its trailing slash."""
    parsed = urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment):
        raise ValueError("请填写模型 API 的 HTTP 地址，不要在地址中填写密钥")
    return url.rstrip("/")


def save(path, data):
    """Atomically write pretty JSON (NaN rejected)."""
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
    tmp.replace(path)


WEIGHT_FIELDS = ("model_weight_bytes", "gpu_weight_bytes", "host_weight_bytes",
                 "parameter_count", "gpu_parameter_count", "gpu_bpw", "total_bpw")

BUILD_FIELDS = ('engine_build', 'engine_binary_sha256', 'engine_backend_sha256')


def valid_build_field(name, value):
    length = 40 if name == 'engine_build' else 64
    return isinstance(value, str) and len(value) == length and bool(re.fullmatch('[0-9a-f]+', value))


# Extra public runtime fields are opt-in by name. Never forward arbitrary API keys.
STRATA_FIELDS = ('model_label', 'model_state', 'input_modalities', 'control_version', 'kv_swa', 'gpu_clock_mhz')
RUNTIME_FIELDS = (
    *STRATA_FIELDS, 'architecture', 'vocab_size', 'suffix_draft',
    'engine_variant', 'mode', 'parallel', 'tp', 'pp', 'spec_method', 'spec', 'drafter', 'draft_tokens',
    'draft_confidence', 'mtp', 'reasoning_budget_tokens', 'thinking_resume', 'flash_attention', 'cuda_graphs',
    'kv_resident', 'kv_grow', 'kv_host_budget', 'kv_disk', 'vram_reserve_mib', 'expert_profile', 'expert_frac',
    'ple_io', 'ple_direct_cache', 'ple_prefetch', 'vision', 'vision_enabled', 'dflash_enabled', 'speculative_mode',
    'git_dirty', 'host_runtime', 'server_runtime', 'prefix_cache_enabled', 'sampling', 'sampling_candidate_limit',
    'default_temp', 'default_top_p', 'default_top_k',
    'default_reasoning_effort', 'gpu_compute_capability', 'memory_type', 'gpu_temp_c', 'gpu_util_pct',
    'gpu_power_w', 'gpu_vram_used_mb', 'gpu_vram_free_mb', 'pcie', 'pcie_gb_s', 'probe_endpoints', 'protocols',
    'stream', 'usage_precise', 'usage_fields',
)
# Measurements and probe diagnostics are not stable configuration or resume identity.
OBSERVATIONS = ('model_state', 'gpu_clock_mhz', 'pcie', 'pcie_gb_s', 'kv_resident', 'gpu_temp_c', 'gpu_util_pct', 'gpu_power_w',
                'gpu_vram_used_mb', 'gpu_vram_free_mb', 'probe_endpoints', 'protocols', 'stream',
                'usage_precise', 'usage_fields')

FIELDS = (
    *STRATA_FIELDS, *WEIGHT_FIELDS, *BUILD_FIELDS,
    'vision_enabled', 'dflash_enabled', 'speculative_mode', 'prefix_cache_enabled',
    'gpu_compute_capability', 'gpu_power_w', 'gpu_vram_free_mb', 'git_dirty', 'host_runtime', 'server_runtime',
    "model", "params", "engine", "engine_version", "engine_variant", "quant", "context", "kv",
    "prefill", "spec", "mode", "backend", "parallel", "tp", "pp", "spec_method", "device", "profile", "vision",
    "mtp", "drafter", "draft_tokens", "draft_confidence", "draft_vocab", "tree", "lookup",
    "suffix_draft", "spec_eager", "spec_host", "split_engine", "gpu_roles", "flash_attention",
    "loop_passes", "mtp_tail", "mtp_confidence", "mtp_vocab", "lookup_max_t",
    "kv_grow", "kv_host_budget", "kv_disk", "kv_disk_budget", "kv_resident", "kv_init_cells",
    "vram_budget", "vram_reserve_mib", "vram_cap_mib", "ram_budget_mib", "ram_reserve_mib",
    "embed_host", "moe_host_mb", "expert_frac", "expert_profile", "ple_io", "ring_slots",
    "prefix_cache_slots", "ple_direct_cache", "ple_prefetch", "thinking_resume", "sampling",
    "prefill_yield_tokens", "gpu_layers", "cpu_threads", "cpu_affinity", "batch_size", "ubatch_size",
    "cuda_graphs", "qcache", "max_queue", "max_images", "image_max_tokens",
    "max_image_tokens", "reasoning_budget_tokens", "answer_room",
    "gpu", "gpu_source", "gpu_count", "vram_gb", "vram_per_gpu_gb", "gpu_driver", "gpu_power_limit_w",
    "gpu_temp_c", "gpu_util_pct", "memory_type",
    "status", "service", "track", "max_seq", "gpu_name", "pid", "uptime_sec", "requests_total",
    "active_requests", "api_key_valid", "sampling_enabled", "sampling_candidate_limit",
    "default_temp", "default_top_p", "default_top_k", "default_reasoning_effort",
    "vram_used_mb", "vram_total_mb", "gpu_vram_used_mb", "gpu_vram_total_mb",
    "last_prompt_tokens", "last_completion_tokens", "last_prefill_tps", "last_decode_tps",
    "last_avg_accept", "last_finish_reason", "last_stop_reason", "last_response_id", "last_timing_complete",
    "n_busy_slots_per_decode", "n_decode_total", "predicted_tokens_seconds", "prompt_seconds_total",
    "prompt_tokens_seconds", "prompt_tokens_total", "requests_deferred", "requests_processing",
    "tokens_predicted_seconds_total", "tokens_predicted_total",
    "parent_model", "format", "family", "parameter_size", "quantization_level",
    "modified_at", "size", "digest", "owned_by", "created",
    "architecture", "context_length", "vocab_size", "head_count", "head_count_kv",
    "embedding_length", "block_count",
    "total_slots", "n_ctx", "model_alias",
    "prompt_tokens", "completion_tokens", "total_tokens",
    "pcie", "pcie_gb_s", "cpu", "cpu_count", "ram_gb", "board", "storage",
    "probe_endpoints", "protocols", "stream", "usage_precise", "usage_fields",
)

_CONTEXT_KEYS = ("context", "context_length", "context_window", "max_context_length",
                 "max_context", "max_seq", "max_seq_len", "max_sequence_length", "max_model_len", "n_ctx")
_CONTEXT_FLAGS = {"--ctx", "--ctx-size", "-c", "--context", "--max-context", "--max-ctx",
                  "--max-seq", "--max-model-len", "--context-length"}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?", re.I)
_QUANT = re.compile(
    r"(?<![a-z0-9])(?:ud[-_])?(?:iq[1-4](?:[-_]?(?:xxs|xs|s|m|nl))?|"
    r"q[2-8][_-](?:[01]|k(?:[_-](?:s|m|l|xl|xxl))?)|nvfp4|mxfp4|fp(?:4|8|16|32)"
    r"(?:[_-]e[45]m[23](?:fn(?:uz)?)?)?|bf16|f(?:16|32)|int(?:4|8)|awq|gptq|exl[23]|"
    r"k[48]v[248]|seal[24]|q4iq)(?![a-z0-9])", re.I,
)
_LABEL = re.compile(r"[\w .,+#()\[\]?®™:|@%=-]{1,256}")
_PRIVATE = re.compile(
    r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b|[\w.+-]+@[\w.-]+|"
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|"
    r"::|(?:\b[0-9a-f]{1,4}:){2}|\b(?:serial(?: number)?|uuid|password|token|api[_ -]?key|authorization)\s*[:=]|\b(?:bearer|secret)\b|"
    r"\b(?:sk-|gh[pousr]_|hf_)[a-z0-9_-]{8,}", re.I,
)
_ENGINES = {
    "qwen4_fast": ("qwen4_fast", "nvfp4"), "qwen4_fast_iq": ("qwen4_fast", "iq"),
    "qwen4_fast_metal": ("qwen4_fast", "metal"), "seppia": ("seppia", ""),
    "strata": ("strata", ""), "strata-q4-lite": ("strata", "q4lite"),
    "polystrata": ("polystrata", ""), "strata_sm-86": ("strata_sm-86", ""),
    "strata-q4lite": ("strata", "q4lite"), "strata-cli": ("strata", ""),
    "llama-server": ("llama.cpp", ""), "llama.cpp": ("llama.cpp", ""),
    "vllm": ("vllm", ""), "vllm.entrypoints.openai.api_server": ("vllm", ""),
    "sglang": ("sglang", ""), "sglang.launch_server": ("sglang", ""),
    "onecat": ("1CatRT", ""), "1catrt": ("1CatRT", ""),
    "ollama": ("ollama", ""),
}
_ENGINES.update({alias: (engine, '') for engine, aliases in {
    'project-maya': ('project-maya', 'project maya', 'maya', 'mayaengine', 'maya-engine'),
    'deepspeed-fastgen': ('deepspeed-fastgen', 'deepspeed-mii', 'mii.entrypoints.openai_api_server', 'deepspeed fastgen'),
    'mlc-llm': ('mlc-llm', 'mlc_llm', 'mlc_llm.serve', 'mlc llm'),
    'llama2.c': ('llama2.c', 'llama2-c'),
    'bitnet.cpp': ('bitnet.cpp', 'bitnet-cpp'),
    'litgpt': ('litgpt', 'litgpt.deploy.serve'),
    'openllm': ('openllm', 'openllm.__main__'),
    'tensorrt-llm': ('tensorrt-llm', 'tensorrt_llm', 'trtllm-serve', 'trt-llm', 'trtllm'),
    'tgi': ('tgi', 'text-generation-inference', 'text-generation-launcher', 'text-generation-router'),
    'powerinfer': ('powerinfer', 'powerinfer-server'),
    'lmdeploy': ('lmdeploy', 'lmdeploy.serve.openai.api_server'),
    'lightllm': ('lightllm', 'lightllm.server.api_server'),
}.items() for alias in aliases})
_ONECAT_FLAGS = {
    "--served-name": "--served-model-name", "--kv-codec": "--kv", "--dflash2-dir": "--dflash2",
    "--no-cudagraph": "--no-cuda-graphs", "--max-concurrency": "--parallel",
    "--mtp-steps": "--draft-tokens", "--default-thinking-budget": "--thinking-budget",
}
_NUMERIC_FLAGS = {
    "--thinking-budget": "reasoning_budget_tokens",
    "--prefill-chunk": "prefill", "--prefill-chunk-size": "prefill",
    "--parallel": "parallel", "--slots": "parallel", "--n-parallel": "parallel", "-np": "parallel",
    "--prefill-yield-tokens": "prefill_yield_tokens", "--kv-resident": "kv_resident",
    "--draft-tokens": "draft_tokens", "--draft-cap": "draft_tokens", "--mtp-max-t": "draft_tokens",
    "--min-confidence": "draft_confidence", "--draft-conf": "draft_confidence",
    "--tree": "tree", "--lookup": "lookup", "--suffix-draft": "suffix_draft",
    "--lookup-max-t": "lookup_max_t", "--mtp-tail": "mtp_tail", "--mtp-conf": "mtp_confidence",
    "--mtp-vocab": "mtp_vocab", "--loop": "loop_passes", "--loop-passes": "loop_passes",
    "--vram-reserve": "vram_reserve_mib", "--vram-reserve-mib": "vram_reserve_mib",
    "--vram-cap-mib": "vram_cap_mib", "--kv-init-cells": "kv_init_cells",
    "--ram-budget-mib": "ram_budget_mib", "--ram-reserve-mib": "ram_reserve_mib",
    "--expert-frac": "expert_frac", "--ring-slots": "ring_slots", "--max-queue": "max_queue",
    "--max-images": "max_images", "--image-max-tokens": "image_max_tokens",
    "--max-image-tokens": "max_image_tokens", "--reasoning-budget-tokens": "reasoning_budget_tokens",
    "--n-gpu-layers": "gpu_layers", "--gpu-layers": "gpu_layers", "-ngl": "gpu_layers",
    "--threads": "cpu_threads", "-t": "cpu_threads", "--batch-size": "batch_size", "-b": "batch_size",
    "--ubatch-size": "ubatch_size", "-ub": "ubatch_size",
}
_CHOICES = {
    "backend": "auto cpu cuda hip vulkan metal rocm nvidia amd intel",
    "drafter": "auto off none dspark dflash dflash2 suffix hybrid mtp lookup eagle eagle3",
    "vision": "auto on off cpu gpu", "embed_host": "auto on off", "kv_grow": "on off",
    "split_engine": "auto on off", "draft_vocab": "auto cjk en cyrillic fr latin",
    "mtp": "auto on off", "ple_io": "auto on off gpu cpu disk ram mmap pread direct",
    "profile": "auto default fast balanced quality low-vram throughput latency",
    "flash_attention": "auto on off", "prefill": "auto on off",
}
_CHOICE_FLAGS = {f"--{field.replace('_', '-')}": field for field in _CHOICES}
_CHOICE_FLAGS.update({"--draft": "drafter", "--drafting": "drafter", "--flash-attn": "flash_attention"})
_TOGGLES = {"--spec-eager": ("spec_eager", True), "--spec-host": ("spec_host", True),
            "--no-cuda-graphs": ("cuda_graphs", False), "--no-qcache": ("qcache", False),
            "--no-vision": ("vision", "off"), "--no-embed-host": ("embed_host", "off"),
            "--no-kv-grow": ("kv_grow", "off"), "--answer-room": ("answer_room", True)}
_QWEN_NUMERIC = {"--pf-chunk": "prefill", "--prefix-cache-slots": "prefix_cache_slots",
                 "--ple-direct-cache": "ple_direct_cache", "--vram-reserve-mb": "vram_reserve_mib"}
_QWEN_TOGGLES = {"--no-prefix-cache": ("prefix_cache_slots", 0), "--vision-cpu": ("vision", "cpu"),
                 "--ple-prefetch": ("ple_prefetch", True), "--no-ple-prefetch": ("ple_prefetch", False),
                 "--enable-b4-thinking-resume": ("thinking_resume", True),
                 "--disable-b4-thinking-resume": ("thinking_resume", False),
                 "--allow-sampling": ("sampling", True), "--no-sampling": ("sampling", False)}
_SIZE_FLAGS = {"--kv-host-budget": "kv_host_budget", "--kv-disk-budget": "kv_disk_budget",
               "--vram-budget": "vram_budget", "--moe-host-mb": "moe_host_mb"}
_PATH_FEATURES = {"--expert-profile": "expert_profile", "--mmproj": "vision",
                  "--vision-path": "vision", "--dflash": "drafter", "--dflash2": "drafter",
                  "--draft-model": "drafter", "--kv-disk-dir": "kv_disk"}


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _number(value):
    if type(value) is int:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 32 and _NUMBER.fullmatch(value):
        return _number(float(value)) if any(c in value.lower() for c in ".e") else int(value)
    return None


def _limit(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}[kKmM]", value):
        value = int(value[:-1]) * (1024 if value[-1].lower() == "k" else 1024**2)
    value = _number(value)
    return value if type(value) is int and value > 0 else None


def _label(value):
    value = _text(value)
    return value if _LABEL.fullmatch(value) and not _PRIVATE.search(value) else ""


def _model_id(value):
    value = _text(value)
    parts = value.split("/")
    if len(parts) > 2 or len(value) > 192 or not all(
        re.fullmatch(r"[\w-][\w.:-]*", part) and part not in {".", ".."} for part in parts
    ):
        return ""
    if len(parts) == 2 and (parts[0].lower() in {"home", "mnt", "tmp", "root", "users", "var", "opt", "srv"}
                            or parts[1].lower().endswith((".gguf", ".safetensors", ".q4iq", ".q4b", ".1cw"))):
        return ""
    return value if not _PRIVATE.search(value) else ""


def _quant(value):
    match = _QUANT.search(_text(value))
    return match[0].lower().replace("-", "_") if match else ""


def _reported_quant(doc):
    # Only explicit model fields may supply custom labels, never a backend or file name.
    for key in ('quant', 'quantization', 'quantization_level'):
        value = _label(doc.get(key))
        if _QUANT.fullmatch(value):
            return _quant(value)
        if value and len(value) <= 96 and (key == 'quantization_level' or value.lower() == 'custom'):
            return value
    return ''


def _minimum(result, field, *values):
    limits = [limit for value in (result.get(field), *values) if (limit := _limit(value)) is not None]
    if limits:
        result[field] = min(limits)


def _command(value):
    if not isinstance(value, str):
        return []
    try:
        if value.lstrip().startswith("{"):
            data = _dict(json.loads(value))
            exe, args = data.get("exe"), data.get("args", [])
            if isinstance(exe, str) and isinstance(args, list) and all(isinstance(arg, str) for arg in args):
                return [exe, *args]
            return []
        lexer = shlex.shlex(value, posix=True, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        words = list(lexer)
        if any(word and set(word) <= set(";&|<>()") for word in words):
            return []
        return words
    except (ValueError, RecursionError):
        return []


def _flags(args):
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            break
        if not arg.startswith("-"):
            continue
        flag, equals, value = arg.partition("=")
        if not equals and index < len(args):
            candidate = args[index]
            if not candidate.startswith("-") or _NUMBER.fullmatch(candidate):
                value = candidate
                index += 1
        yield flag, value


def _launch(args):
    if not args:
        return {}
    name = args[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    tail = args[1:]
    env = {}
    if name == "env" or re.match(r"[a-z_][a-z_0-9]*=", args[0], re.I):
        command = tail if name == "env" else args
        while command and re.match(r"[a-z_][a-z_0-9]*=", command[0], re.I):
            key, _, value = command[0].partition("=")
            if key == "CUDA_VISIBLE_DEVICES" and re.fullmatch(r"\d+(?:,\d+)*", value, re.ASCII):
                env["device"] = value
            elif key == "QWEN4_THINK_RESUME" and value in {"0", "1"}:
                env["thinking_resume"] = value == "1"
            command = command[1:]
        if not command:
            return {}
        name = command[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        tail = command[1:]
        args = command
    if re.fullmatch(r"python(?:[0-9.]+)?", name) and tail:
        while tail and tail[0] in {"-u", "-B", "-E", "-I", "-s", "-S"}:
            tail = tail[1:]
        command = tail[1:] if tail and tail[0] == "-m" else tail
        if command and (command[0].replace("\\", "/").rsplit("/", 1)[-1].lower() in _ENGINES or command[0].endswith(".py")):
            data = _launch(command)
            if data:
                if data["engine"] != "qwen4_fast":
                    env.pop("thinking_resume", None)
                return env | data
        return {}
    options = list(_flags(tail))
    names = {flag for flag, _ in options}
    engine, variant = _ENGINES.get(name, ("", ""))
    command = _command(dict(options).get("--engine-cmd")) if name == "serve.py" else []
    binary = command[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") if command else ""
    native_qwen = _ENGINES.get(binary, ("", ""))[0] == "qwen4_fast"
    if not engine:
        if ({"--serve-stdin", "--max-seq"} <= names or
                (name == "serve.py" and (native_qwen or {"--track", "--iq-model"} & names
                                         or "qwen4_fast" in args[0]))):
            engine = "qwen4_fast"
        elif "--drafter" in names or any(flag == "--quant" and "dense=" in val for flag, val in options):
            engine = "seppia"
        elif {"--native", "--pack"} <= names or {"--drafting", "--split-engine"} <= names:
            engine = "strata"
    if not engine:
        return {}
    if engine != "qwen4_fast":
        env.pop("thinking_resume", None)
    data = env | {"engine": engine}
    if variant:
        data["engine_variant"] = variant
    if "--serve-stdin" in names:
        data["mode"] = "stdin"
    elif ("--serve" in names or "serve" in tail[:2] or name == "llama-server" or name.endswith("api_server")
          or engine == "strata" and tail[:1] == ["launch"]):
        data["mode"] = "http"
    for flag, raw in options:
        _launch_option(data, flag, raw.lower(), engine, raw)
    if engine == "qwen4_fast" and name == "serve.py":
        if "--iq-model" in names:
            data["engine_variant"] = "iq"
        if native_qwen:
            nested = _launch(command)
            # With --engine-cmd, the wrapper does not pass its own context setting through.
            data.pop("context", None)
            nested.pop("model", None)
            if "sampling" in data:
                nested.pop("sampling", None)
            nested.pop("thinking_resume", None)
            nested.pop("mode", None)
            data.update(nested)
            data.setdefault("mode", "http")
    if engine == "strata":
        folders = Path(args[0].lower()).parts
        for fork in ("polystrata", "strata_sm-86"):
            if fork in folders:
                data["engine"] = fork
    if engine == "1CatRT" and data.get("draft_tokens") == 0:
        data["spec"] = "off"
    elif "spec" not in data:
        if "drafter" in data:
            data["spec"] = data["drafter"]
        elif data.get("mtp") == "on":
            data["spec"] = "mtp"
    if variant == "nvfp4":
        data.setdefault("quant", "nvfp4")
    return data


def _launch_option(data, flag, value, engine, raw):
    if engine == "1CatRT":
        flag = _ONECAT_FLAGS.get(flag, flag)
    if flag in _CONTEXT_FLAGS:
        _minimum(data, "context", value)
    elif engine == "qwen4_fast" and flag in _QWEN_NUMERIC:
        if (number := _number(value)) is not None and type(number) is int and number >= 0:
            data[_QWEN_NUMERIC[flag]] = number
    elif engine == "qwen4_fast" and flag in _QWEN_TOGGLES:
        field, enabled = _QWEN_TOGGLES[flag]
        data[field] = enabled
    elif flag in _TOGGLES:
        field, enabled = _TOGGLES[flag]
        data[field] = enabled
    elif flag in _NUMERIC_FLAGS or (flag == "--batch" and engine == "strata"):
        number = _number(value)
        if engine == "1CatRT" and flag in {"--parallel", "--draft-tokens", "--thinking-budget", "--prefill-chunk"}:
            if type(number) is not int or number < 0 or (flag == "--parallel" and number == 0):
                return
        if number is not None:
            data[_NUMERIC_FLAGS.get(flag, "parallel")] = number
    elif flag in _SIZE_FLAGS:
        if value in {"auto", "off"} or re.fullmatch(r"\d+(?:\.\d+)?\s*(?:[kmg]i?b?|b)?", value):
            data[_SIZE_FLAGS[flag]] = value
    elif flag in {"--gpu", "--device"} and re.fullmatch(r"\d+(?:,\d+)*", value):
        data["device"] = int(value) if len(value) <= 9 and value.isascii() and value.isdigit() else value
    elif flag == "--gpu-roles" and re.fullmatch(r"\d+=(?:main|helper|off)(?:,\d+=(?:main|helper|off))*", value):
        data["gpu_roles"] = value
    elif flag in {"--kv", "--kv-cache-dtype", "--cache-type-k", "--cache-type-v", "-ctk", "-ctv"}:
        if value in {"auto", "f16", "f32"} or _QUANT.fullmatch(value):
            data["kv"] = value
    elif flag == "--mode" and value in {"hybrid", "dflash2", "nospec"}:
        data["mode"] = value
    elif flag in {"--quant", "--quantization", "--track", "--model", "-m", "--model-path", "--native", "--pack", "--iq-model"}:
        if flag == "--quant" and engine == "seppia" and "=" in value:
            for component in value.split(","):
                key, _, fmt = component.partition("=")
                if key in {"dense", "exl3_dense", "kv"} and (quant := _quant(fmt)) and _QUANT.fullmatch(fmt):
                    data["kv" if key == "kv" else "quant"] = quant
        elif flag in {"--model", "-m", "--model-path", "--native", "--pack", "--iq-model"}:
            parts = value.replace("\\", "/").rstrip("/").split("/")
            candidate = _quant(parts[-1])
            if candidate in {"", "q4iq"} and len(parts) > 1 and _QUANT.fullmatch(parts[-2]):
                candidate = _quant(parts[-2])
            if candidate:
                data.setdefault("quant", candidate)
        elif _QUANT.fullmatch(value):
            data["quant"] = _quant(value)
    elif flag == "--model-id" or flag == "--served-model-name":
        if model := _model_id(raw):
            data["model"] = model
    elif flag == "--spec":
        if value == "" and engine == "seppia":
            data["spec"] = "dspark"
        elif (number := _number(value)) is not None:
            data["spec"] = number
    elif flag in _PATH_FEATURES and value:
        field = _PATH_FEATURES[flag]
        data[field] = "dflash2" if field == "drafter" else True
    elif flag == "--kv-disk" and value:
        data["kv_disk"] = value if value in {"auto", "off"} else True
    elif flag in _CHOICE_FLAGS:
        field = _CHOICE_FLAGS[flag]
        if value in _CHOICES[field].split():
            data[field] = value
        elif field in {"kv_grow", "embed_host", "flash_attention"} and not value:
            data[field] = "on"
        elif field in {"vision", "mtp"} and (value or engine == "seppia"):
            data[field] = "on"
        elif field == "prefill" and (number := _number(value)) is not None:
            data[field] = number


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_json(url, api_key, warnings=None):
    headers = {"Accept": "application/json"}
    if api_key and "\n" not in api_key and "\r" not in api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(Request(url, headers=headers), timeout=3) as response:
            limit = 2 * 1024**2
            body = response.read(limit + 1)
            return _dict(strict_json(body)) if len(body) <= limit else {}
    except HTTPError as error:
        error.close()
        hint = {
            401: "认证失败。请检查服务是否要求 API Key 或密钥是否正确。",
            403: "访问被拒绝。请检查 API Key 权限和服务访问限制。",
            404: "找不到模型列表。请确认端口正确，基础地址以 /v1 结尾。",
            429: "请求受到限制，请稍后重试。",
            503: "服务暂不可用，请确认模型已加载完成。",
        }.get(error.code, "请检查推理服务日志和 OpenAI 兼容接口设置。")
        message = f"模型列表请求失败（HTTP {error.code}）。{hint}"
    except OSError as error:
        if isinstance(getattr(error, "reason", error), TimeoutError):
            message = "模型服务响应超时。请等待模型加载完成，或检查服务是否繁忙。"
        else:
            message = "无法连接模型服务。请确认推理引擎已启动，并核对 HTTP/HTTPS 协议和监听端口。"
    except (ValueError, http.client.HTTPException, RecursionError):
        message = "模型列表响应格式异常。请确认该端口提供 OpenAI 兼容 API，且返回 JSON。"
    if warnings is not None:
        warnings.append(message)
    return {}


def _post_probe(url, api_key, payload, extra=None, stream=False, timeout=20):
    """Send one tiny request for the capability scan; returns (status, content type, body prefix)."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
    if api_key and "\n" not in api_key and "\r" not in api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra:
        headers.update(extra)
    request = Request(url, json.dumps(payload).encode(), headers, method="POST")
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=timeout) as response:
            limit = 4096 if stream else 1024 * 1024
            return response.status, response.headers.get("Content-Type", ""), response.read(limit)
    except HTTPError as error:
        error.close()
        return error.code, "", b""
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return None, "", b""


_SCAN_ENDPOINTS = ("health", "props", "version", "metrics", "metrics.json", "server_info",
                   "get_server_info", "api/v0/models", "v1/status", "api/version", "api/health",
                   "api/inference/status", "api/tags", "api/show", "api/ps", "v1/usage",
                   "api/usage/token", "v1/telemetry")
_TARNIK_BUILD = re.compile(r'tarnik-(\d+\.\d+\.\d+(?:-rc\.\d+)?)-(?P<commit>[a-f0-9]{7,40})-(rust-host)')
_PRECISE_USAGE = ("timings.cache_n", "timings.prompt_ms", "usage.prompt_tokens_details.cached_tokens",
                  "usage.prompt_eval_cached_count", "usage.prompt_eval_duration", "usage.timings.prefill_s")


def _http_raw(url, api_key, timeout=3, limit=2 * 1024**2):
    """GET returning (status, content type, body) so text and JSON endpoints can both be parsed."""
    headers = {"Accept": "application/json, text/plain, */*"}
    if api_key and "\n" not in api_key and "\r" not in api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(Request(url, headers=headers), timeout=timeout) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read(limit)
    except HTTPError as error:
        error.close()
        return error.code, "", b""
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return None, "", b""


def _prometheus(text):
    """Parse Prometheus exposition counters (llamacpp:* etc.) into scalar fields."""
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0].split("{", 1)[0].split(":")[-1]
        name = re.sub(r"[^a-z0-9_]", "_", name.lower())
        if name not in WEIGHT_FIELDS and (value := _number(parts[-1])) is not None:
            data[name] = value
    return data


def _model_ids(doc):
    return {_text(doc.get(k)) for k in ("id", "model_id", "model_alias", "model")} - {""}


def _model_gpu(doc):
    names = {_label(doc[k]) for k in ("gpu", "gpu_name") if _text(doc.get(k))}
    return names.pop() if len(names) == 1 else ""


def _model_record(doc, model):
    """Ollama /api/tags//api/ps and LM Studio model lists: scalars + details + model_info."""
    models = doc.get("models") or doc.get("data") or []
    if not isinstance(models, list) or not models or (model and _model_ids(doc) - {model}):
        return {}
    matches = [m for m in models if isinstance(m, dict)
               and (not model or (_model_ids(m) or {_text(m.get("name"))}) == {model})]
    if len(matches) != 1:
        return {}
    chosen, = matches
    out = _endpoint_fields(chosen, model)
    for key in ("details", "model_info"):
        nested = _dict(chosen.get(key))
        if model and _model_ids(nested) - {model}:
            continue
        out.update(_endpoint_fields(nested))
    if model and (quant := _reported_quant(out)):
        out.setdefault('quant', quant)
    return out


def _version_field(doc):
    build = _text(doc.get("version")) or _text(doc.get("build_info"))
    if _TARNIK_BUILD.fullmatch(build):
        return {}  # Only model-bound props establish Tarnik's version.
    return {"engine_build": build} if build else {}


def _tarnik_alias(url, api_key, models, target, primary):
    # Case alone cannot distinguish an alias from a separate model.
    if not primary or primary == target or primary.casefold() != target.casefold():
        return False
    for name in (primary, target):
        listed = [row for row in models if row.get("id") == name]
        if len(listed) != 1 or _model_ids(listed[0]) != {name}:
            return False
    mapping = _http_json(urlunsplit(url._replace(path=url.path[:-3] + "/api/v1/models")), api_key).get("models")
    if not isinstance(mapping, list):
        return False
    for name in (primary, target):
        matches = [row for row in mapping if _dict(row).get("key") == name]
        if len(matches) != 1:
            return False
        instances = matches[0].get("loaded_instances")
        if not isinstance(instances, list) or len(instances) != 1 or _dict(instances[0]).get("id") != primary:
            return False
    return True


def _endpoint_inventory(url, api_key, model, budget=10.0):
    """Probe every standard/mapped endpoint; engines implement different subsets and maps,
    so collect whatever each returns rather than assuming a fixed schema. Bounded by a
    total time budget so a hung endpoint cannot stall the interactive probe."""
    base = urlunsplit(url._replace(path=url.path[:-3] or "/")).rstrip("/")
    fields, found = {}, []
    deadline = time.monotonic() + budget
    for name in _SCAN_ENDPOINTS:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        status, ctype, body = _http_raw(f"{base}/{name}", api_key, timeout=min(3.0, remaining))
        if status != 200:
            continue
        found.append(name)
        if "text/plain" in ctype:
            fields.update(_prometheus(body.decode("utf-8", "replace")))
            continue
        try:
            doc = strict_json(body)
        except (ValueError, RecursionError):
            continue
        if not isinstance(doc, dict) or model and _model_ids(doc) - {model}:
            continue
        if name == 'v1/telemetry':
            fields['_telemetry'] = doc
        if name in ('health', 'version', 'api/version', 'api/ps', 'api/tags'):
            fields['_' + name] = doc
        if name == 'v1/status' and doc.get('service') in ('strata', 'tundra', 'maya'):
            continue  # This endpoint's engine is a version string, not an engine name.
        if name == 'v1/telemetry' and isinstance(doc.get('model'), dict):
            continue  # Nested model telemetry is handled by the schema-specific parser.
        fields.update(_endpoint_fields(doc, model))
        fields.update(_model_record(doc, model))
        fields.update(_version_field(doc))
        for key in ("default_generation_settings", "modalities"):
            fields.update(_endpoint_fields(doc.get(key)))
    return fields, found


def _ping(url, api_key, payload):
    status, _, body = _post_probe(url, api_key, payload, timeout=30)
    try:
        reply = _dict(json.loads(body)) if status == 200 else {}
    except (ValueError, RecursionError):
        reply = {}
    return status, {} if reply.get("error") else reply


def _capabilities(url, api_key, model, scan_endpoints=True, *, station=False, exam_only=False, instance=None):
    """Scan engine endpoints, supported API protocols and exact usage reporting.

    Exam auto-selection tries Responses, Chat, then Messages before starting a paper.
    """
    data = {}
    if scan_endpoints:
        inventory, found = _endpoint_inventory(url, api_key, instance or model)
        data.update(inventory)
        if found:
            data["probe_endpoints"] = ", ".join(found).replace("/", "_")
    if not model:
        return data
    chat = urlunsplit(url._replace(path=url.path + "/chat/completions"))
    payload = {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}
    protocols = []
    settings = dict(stream=False, seed=42, temperature=0) if station else {}
    status, response = _ping(urlunsplit(url._replace(path=url.path + "/responses")), api_key,
                             dict(settings, model=model, input="ping", max_output_tokens=16 if station else 1))
    if station and (status is None or status == 429 or status >= 500 and status != 501):
        return data
    if response.get("status") in ("completed", "incomplete") and isinstance(response.get("output"), list):
        protocols.append("OpenAI Responses")
        if exam_only:
            return {"protocols": protocols[0]}
    status, doc = _ping(chat, api_key, dict(settings, **payload) | {"max_tokens": 16 if station else 1})
    if station and (status is None or status == 429 or status >= 500 and status != 501):
        return data
    choices = doc.get("choices")
    if isinstance(choices, list) and len(choices) == 1 and isinstance(_dict(choices[0]).get("message"), dict):
        protocols.append("OpenAI Chat")
        fields = []
        timings, usage = _dict(doc.get("timings")), _dict(doc.get("usage"))
        for key in ("cache_n", "prompt_n", "prompt_ms", "predicted_n", "predicted_ms"):
            if key in timings:
                fields.append("timings." + key)
        for phase, alias in (("prompt", "prefill_tokens_per_second"),
                             ("predicted", "decode_tokens_per_second")):
            for key in (phase + "_per_second", alias, phase + "_per_token_ms"):
                if key in timings:
                    fields.append("timings." + key)
                    break
        if "cached_tokens" in _dict(usage.get("prompt_tokens_details")):
            fields.append("usage.prompt_tokens_details.cached_tokens")
        for key in ("prefill_s", "decode_s"):
            if key in _dict(usage.get("timings")):
                fields.append("usage.timings." + key)
        for key in ("prompt_eval_cached_count", "prompt_eval_duration", "eval_duration"):
            if key in usage:
                fields.append("usage." + key)
        for name in ('draft_n', 'draft_n_accepted', 'thought_n', 'read_ms', 'expert_n'):
            if name in timings:
                fields.append('timings.' + name)
        data["usage_precise"] = any(field in fields for field in _PRECISE_USAGE)
        # A longer label would be discarded in full by the metadata filter.
        while len(", ".join(fields)) > 256:
            fields.pop()
        if fields:
            data["usage_fields"] = ", ".join(fields)
    if exam_only and protocols:
        return {"protocols": ", ".join(protocols)}
    if not exam_only:
        status, content_type, _ = _post_probe(
            chat, api_key, dict(payload, stream=True, stream_options={"include_usage": True}), stream=True)
        data["stream"] = status == 200 and "text/event-stream" in content_type
    anthropic = {"anthropic-version": "2023-06-01"}
    if api_key and "\n" not in api_key and "\r" not in api_key:
        anthropic["x-api-key"] = api_key
    status, _, raw = _post_probe(urlunsplit(url._replace(path=url.path + '/messages')), api_key,
                                  dict(payload, stream=False, temperature=0, max_tokens=16 if station else 1),
                                  extra=anthropic)
    if status == 200:
        try:
            reply = _dict(strict_json(raw))
        except (ValueError, RecursionError):
            reply = {}
        if (reply.get('type') == 'message' and reply.get('role') == 'assistant'
                and isinstance(reply.get('content'), list) and not reply.get('error')):
            protocols.append('Anthropic Messages')
    if protocols:
        data["protocols"] = ", ".join(protocols)
    return data


def _endpoint(value):
    try:
        url = urlsplit(_text(value))
        path = url.path.rstrip("/")
        if (url.scheme in {"http", "https"} and url.hostname and url.username is None
                and not url.query and not url.fragment and path.endswith("/v1") and url.port != 0):
            return url._replace(path=path), url.port or (443 if url.scheme == "https" else 80)
    except ValueError:
        pass
    return None, None


def _address(value):
    try:
        address = ipaddress.ip_address(value)
        if isinstance(address, ipaddress.IPv6Address):
            return address.ipv4_mapped or ipaddress.IPv6Address(address.packed)
        return address
    except ValueError:
        return None


class _InterfaceAddress(ctypes.Structure):
    pass


_InterfaceAddress._fields_ = [
    ("next", ctypes.POINTER(_InterfaceAddress)), ("name", ctypes.c_void_p),
    ("flags", ctypes.c_uint), ("address", ctypes.c_void_p),
]


def _is_local(host):
    address = _address(host)
    if host == "localhost" or (address and address.is_loopback):
        return True
    if not address or address.is_unspecified or address.is_multicast or not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None)
        interfaces = ctypes.POINTER(_InterfaceAddress)()
        if libc.getifaddrs(ctypes.byref(interfaces)) != 0:
            return False
    except (OSError, AttributeError):
        return False
    family, offset = (socket.AF_INET, 4) if address.version == 4 else (socket.AF_INET6, 8)
    try:
        entry = interfaces
        while entry:
            item = entry.contents
            if item.address and ctypes.c_ushort.from_address(item.address).value == family:
                if ctypes.string_at(item.address + offset, len(address.packed)) == address.packed:
                    return True
            entry = item.next
        return False
    finally:
        libc.freeifaddrs(interfaces)


def valid_weight(field, value):
    if field.endswith("_bpw"):
        return type(value) in (int, float) and 0 < value <= 64
    return type(value) is int and (0 if field == "host_weight_bytes" else 1) <= value < 2**53


def _weights(source):
    fields = {key: _number(source.get(key)) for key in WEIGHT_FIELDS}
    fields["parameter_count"] = fields["parameter_count"] or _limit(source.get("n_params"))
    fields["model_weight_bytes"] = (fields["model_weight_bytes"] or _limit(source.get("model_size_bytes"))
                                    or _limit(source.get("total_weight_bytes")))
    return {k: v for k, v in fields.items() if valid_weight(k, v)}


def collect_weights(url, key, model, metadata):
    """Manual runs may skip discovery. Only query read-only model metadata, never generate tokens."""
    if not any(k in metadata for k in WEIGHT_FIELDS):
        data = _api(url, key, model)
        metadata.update({k: data[k] for k in WEIGHT_FIELDS if k in data})


def _model_sources(root, owner):
    for source in (root, *(_dict(root.get(key)) for key in ("meta", "metadata", "limits", "default_generation_settings", "modalities"))):
        if not (_model_ids(source) - {owner}):
            yield source


def _api(url, api_key, requested, warnings=None, response=None, *, minimal=False):
    endpoint = urlunsplit(url._replace(path=url.path + "/models"))
    if response is None:
        response = _http_json(endpoint, api_key) if warnings is None else _http_json(endpoint, api_key, warnings)
    models = response.get("data")
    if warnings is not None and not warnings:
        if not isinstance(models, list) or any(not _text(_dict(m).get("id")) for m in models):
            warnings.append("模型列表格式异常。请确认 /v1/models 返回含模型 ID 的 data 数组。")
        elif not models:
            warnings.append("已连接服务，但模型列表为空。请先加载模型，再重新检测。")
        elif requested and not any(m["id"] == requested for m in models):
            warnings.append("服务未列出指定的模型 ID。请核对名称，或清空模型 ID 后重新检测。")
    models = [_dict(item) for item in models] if isinstance(models, list) else []
    target = requested or (_text(models[0].get("id")) if models else "")
    matches = [m for m in models if m.get("id") == target]
    selected = matches[0] if len(matches) == 1 and _model_ids(matches[0]) == {target} else {}
    if minimal:
        safe = _model_id(target)
        if not safe or api_key and api_key in safe:
            return {}
        data = {"model": safe}
        for source in _model_sources(selected, target):
            _minimum(data, "context", *(source.get(key) for key in _CONTEXT_KEYS))
        if data.get("context", 0) > 10_000_000:
            del data["context"]
        return data
    props = _http_json(urlunsplit(url._replace(path=url.path[:-3] + "/props")), api_key)
    prop_model = next((_text(props[key]) for key in ("model_id", "model_alias", "model")
                       if _text(props.get(key))), "")
    data = {}
    stamp = _TARNIK_BUILD.fullmatch(_text(props.get("build_info")))
    instance = target or prop_model
    if selected and stamp and _model_ids(props) == {prop_model}:
        if prop_model == target or _tarnik_alias(url, api_key, models, target, prop_model):
            instance = prop_model
            if instance != target:
                data["model_alias"] = instance
            data.update(engine="Tarnik", engine_version=stamp[1], engine_variant=stamp[3], _tarnik_stamp=stamp)
    if (target and _model_ids(props) - {instance}) or (
        not prop_model and models and (len(models) > 1 or not selected)
    ):
        props = {}
        prop_model = ""
        instance = target
    if selected.get('owned_by') == 'strata' and not _model_ids(_dict(selected.get('meta'))) - {target}:
        data['_strata'] = selected
    if model := _model_id(target or prop_model):
        data["model"] = model
    for root, owner in ((selected, target), (props, instance)):
        for source in _model_sources(root, owner):
            _minimum(data, "context", *(source.get(key) for key in _CONTEXT_KEYS))
            if selected or prop_model:
                data.update(_weights(source))
            if (count := _limit(source.get("n_params"))) and count < 2**53:
                # llama.cpp pairs tensor bytes with an exact count in data[].meta.
                if source is selected.get("meta") and (size := _limit(source.get("size"))) and size < 2**53:
                    data.setdefault("model_weight_bytes", size)
                data["params"] = f"{count / 1e9:.3g}B" if count >= 1e9 else f"{count / 1e6:.3g}M"
            if (root is selected or prop_model) and (gpu := _model_gpu(source)):
                data["gpu"] = gpu
            if quant := _reported_quant(source):
                data['quant'] = quant
            details = _dict(source.get('details'))
            if details and not (_model_ids(details) - {owner}) and (quant := _reported_quant(details)):
                data.setdefault('quant', quant)
            for key in ("engine", "engine_version", "version", "kv", "kv_cache_dtype", "prefill", "spec", "vision"):
                value = source.get(key)
                field = {"version": "engine_version", "kv_cache_dtype": "kv"}.get(key, key)
                if field == "engine":
                    identity = _ENGINES.get(_text(value).lower())
                    if identity:
                        data[field] = identity[0]
                    elif name := _label(value):
                        data.setdefault(field, name)
                    continue
                elif field == "engine_version":
                    value = _text(value)
                    if not re.fullmatch(r"(?:v?\d+\.\d+(?:\.\d+)?(?:[-+][a-z0-9.-]+)?|b\d+|[a-f0-9]{7,12})", value, re.I):
                        value = None
                elif field == "kv":
                    value = _quant(value) if _QUANT.fullmatch(_text(value)) else None
                elif field == "prefill":
                    value = _number(value) if value != "auto" else value
                elif field == "spec":
                    value = value if type(value) is bool or _text(value) in _CHOICES["drafter"].split() else _number(value)
                if value is not None:
                    data[field] = value
    if selected:
        _card_fields(selected, props, data)
        data['_card'] = selected
    return data


_OWNERS = {'llamacpp': 'llama.cpp', 'seppia': 'seppia', 'vllm': 'vllm', 'sglang': 'sglang',
           'deepspeed-mii': 'deepspeed-fastgen', 'MLC-LLM': 'mlc-llm', 'tensorrt_llm': 'tensorrt-llm',
           'lmdeploy': 'lmdeploy', 'lightllm': 'lightllm',
           'unsloth-studio': 'Unsloth Studio', 'basalt': 'basalt', 'tundra': 'tundra', 'pyroclast': 'pyroclast'}


def _card_fields(row, props, data):
    """Only use the selected model card and its matching /props. Never infer a fork from its parent."""
    def bound(value):
        doc = _dict(value)
        return {} if _model_ids(doc) - {row['id']} else doc

    owner = _text(row.get('owned_by'))
    if identity := _ENGINES.get(_text(row.get('engine_name')).lower()):
        data.setdefault('engine', identity[0])
    if owner != row['id'] and owner in _OWNERS:
        data.setdefault('engine', _OWNERS[owner])
    state = _dict(row.get('status')).get('value', row.get('state'))
    if state in ('loaded', 'unloaded', 'ready', 'loading', 'failed', 'draining', 'parked'):
        data['model_state'] = state
    elif type(row.get('loaded')) is bool:
        data['model_state'] = 'loaded' if row['loaded'] else 'unloaded'
    modes = bound(row.get('architecture')).get('input_modalities', row.get('input_modalities'))
    if isinstance(modes, list) and 'text' in modes:
        data['input_modalities'] = ', '.join(k for k in ('text', 'image', 'audio', 'video') if k in modes)
        data.setdefault('vision_enabled', 'image' in modes)
    vision = bound(props.get('modalities')).get('vision')
    if type(vision) is bool:
        data.setdefault('vision_enabled', vision)
    defaults = bound(bound(props.get('default_generation_settings')).get('params'))
    if owner == 'seppia':
        defaults = bound(row.get('sampling_defaults'))
    for key, field, maximum in (('temperature', 'default_temp', 100), ('top_p', 'default_top_p', 1),
                                ('top_k', 'default_top_k', 10**7)):
        value = defaults.get(key)
        if type(value) in (int, float) and 0 <= value <= maximum and (key != 'top_k' or type(value) is int):
            data.setdefault(field, value)
    meta = _dict(row.get('meta'))
    if owner == 'llamacpp' and not _model_ids(meta) - {row['id']}:
        if type(meta.get('n_vocab')) is int and 0 < meta['n_vocab'] <= 10**7:
            data['vocab_size'] = meta['n_vocab']
        ftype = _text(meta.get('ftype') or props.get('model_ftype'))
        if match := re.fullmatch(r'(Q[3-5]_K) - (Small|Medium|Large)', ftype):
            ftype = match[1] + '_' + match[2][0]
        if re.fullmatch(r'(?:I?Q[1-8]_[A-Z0-9_]+|B?F(?:16|32)|NVFP4)(?: - [0-9.]+ bpw)?', ftype):
            data.setdefault('quant', ftype.split()[0])
    if owner == 'unsloth-studio' and (label := _label(row.get('display_name'))) and len(label) <= 96:
        data['model_label'] = label
    card = bound(row.get('basalt')) if owner == 'basalt' else {}
    if re.fullmatch(r'[\w.+-]{1,64}', _text(card.get('kv'))):
        data.setdefault('kv', card['kv'])
    count = card.get('gpus')
    if type(count) is int and 0 < count <= 1024 and state == 'loaded':
        data.setdefault('gpu_count', count)
    slots = props.get('total_slots', card.get('slots'))
    if type(slots) is int and 0 < slots <= 10**7:
        data.setdefault('parallel', slots)
    stamp = re.fullmatch(r'(Strata|PolyStrata|Tundra|basalt) (v?\d+\.\d+(?:\.\d+)?(?:[-+][a-zA-Z0-9.-]+)?)',
                         _text(props.get('build_info')))
    if stamp and (stamp[1] != 'Strata' or owner == 'strata'):
        data.setdefault('engine', stamp[1] if stamp[1] == 'Strata' else stamp[1].lower())
        if data['engine'].lower() == stamp[1].lower():
            data.setdefault('engine_version', stamp[2])


def _terminal(doc, model, data, no_gpu):
    """Strata terminal v1. A host inventory or a recent request does not identify the selected GPUs."""
    card = _dict(doc.get('model'))
    if (doc.get('source') != 'server-v1' or type(doc.get('schema_version')) is not int or doc['schema_version'] != 1
            or _model_ids(doc) - {model} or card.get('id') != model or _model_ids(card) != {model}):
        return
    context = card.get('context')
    if type(context) is int and 2048 <= context <= 10**7:
        _minimum(data, 'context', context)
    if type(card.get('vision')) is bool:
        data.setdefault('vision_enabled', card['vision'])
    if type(card.get('loaded')) is bool:
        data.setdefault('model_state', 'loaded' if card['loaded'] else 'unloaded')
    slots = _dict(doc.get('work')).get('slots_effective')
    if type(slots) is int and 0 < slots <= 10**7:
        data['parallel'] = slots
    ids = _dict(doc.get('topology')).get('selected_devices')
    devices = doc.get('devices')
    if (no_gpu or card.get('loaded') is not True or data.get('model_state') == 'unloaded'
            or not isinstance(ids, list) or not 0 < len(ids) <= 16 or not isinstance(devices, list)
            or not all(type(i) is int and 0 <= i < 1024 for i in ids) or len(set(ids)) != len(ids)):
        return
    cards = [d for d in devices if isinstance(d, dict) and type(d.get('index')) is int and d['index'] in ids]
    if len(cards) != len(ids) or {d['index'] for d in cards} != set(ids):
        return
    names = list(dict.fromkeys(_label(d.get('name')) for d in cards))
    gpu = ' | '.join(names)
    if not all(names) or len(gpu) > 96 or data.get('gpu', gpu) != gpu or data.get('gpu_count', len(ids)) != len(ids):
        return
    data.update(gpu=gpu, gpu_count=len(ids), gpu_source='api')
    for key, field, unit, maximum in (('mem_total', 'vram_gb', 2**30, 10**6), ('power_limit', 'gpu_power_limit_w', 1, 10**5),
                                       ('mem_used', 'gpu_vram_used_mb', 2**20, 10**9), ('power', 'gpu_power_w', 1, 10**5)):
        values = [d.get(key) for d in cards]
        if all(type(v) in (int, float) and 0 <= v <= maximum * unit for v in values) and sum(values) <= maximum * unit:
            if key in ('mem_total', 'power_limit') and not all(values):
                continue
            data[field] = sum(values) / unit
            if key == 'mem_total' and len(set(values)) == 1:
                data['vram_per_gpu_gb'] = values[0] / unit
    if len(cards) == 1:
        gen, width = cards[0].get('pcie_gen'), cards[0].get('pcie_width')
        if type(gen) is int and 0 < gen <= 10 and type(width) is int and 0 < width <= 32:
            data['pcie'] = f'Gen{gen} x{width}'
        for key, field in (('temp', 'gpu_temp_c'), ('util', 'gpu_util_pct')):
            value = cards[0].get(key)
            if type(value) in (int, float) and 0 <= value <= (100 if key == 'util' else 200):
                data[field] = value


def _service_fields(url, key, row, extra, data, scan, no_gpu):
    model = row['id']

    def read(path):
        if scan:
            return _dict(extra.get('_' + path))
        return _http_json(urlunsplit(url._replace(path=url.path[:-3] + '/' + path)), key)

    health = _dict(extra.get('_health'))
    if _model_ids(health) != {model}:
        health = {}
    version = None
    owner = _text(row.get('owned_by'))
    # TGI repeats the model ID as owner. Confirm the router before using its limits.
    if owner == model and data.get('engine') in (None, 'tgi'):
        info = _http_json(urlunsplit(url._replace(path=url.path[:-3] + '/info')), key)
        if (info.get('router') == 'text-generation-router' and info.get('model_id') == model
                and _model_ids(info) == {model}):
            data['engine'] = 'tgi'
            version = info.get('version')
            limit = info.get('max_total_tokens')
            if type(limit) is int and 2048 <= limit <= 10**7:
                _minimum(data, 'context', limit)
    elif owner == 'vllm':
        info = read('version')
        if not _model_ids(info) - {model}:
            version = info.get('version')
    elif owner in ('pyroclast', 'tundra') and owner in (health.get('engine'), health.get('service')):
        version = health.get('version')
        if owner == 'pyroclast':
            if arch := _label(health.get('arch')):
                data['architecture'] = arch
            if type(health.get('vision')) is bool:
                data.setdefault('vision_enabled', health['vision'])
    elif 'ablate' in health and 'history_thinking' in health and 'model_label' in health:
        data.setdefault('engine', 'project-maya')
        version = health.get('version')
        if label := _label(_text(health.get('model_label')).replace(' · ', ' - ')):
            data['model_label'] = label
    elif owner in ('library', 'ollama') or (':' in model and owner and '/' in model):
        # Ollama uses the model namespace as owner. Confirm using the exact running/tagged model.
        for path in ('api/ps', 'api/tags'):
            rec = _model_record(read(path), model)
            if not rec or rec.get('model') != model or rec.get('name') != model or not rec.get('digest'):
                continue
            info = read('api/version')
            if _model_ids(info) - {model}:
                break
            version = info.get('version')
            data.setdefault('engine', 'ollama')
            if quant := _label(rec.get('quantization_level')):
                data.setdefault('quant', quant)
            if family := _label(rec.get('family')):
                data.setdefault('architecture', family)
            if path == 'api/ps':
                _minimum(data, 'context', rec.get('context_length'))
            break
    if re.fullmatch(r'v?\d+\.\d+(?:\.\d+)?(?:[-+][a-zA-Z0-9.-]+)?', _text(version)):
        data.setdefault('engine_version', version)
    if (not _dict(row.get('meta')).get('instanceId') and
            _text(data.get('engine')).lower() in ('', 'strata', 'tundra', 'polystrata', 'strata-rdna3')):
        _terminal(_dict(extra.get('_telemetry')), model, data, no_gpu)


def _strata(url, row, data, no_gpu):
    """Bind Desktop telemetry to this model and instance. Never retain the management documents."""
    meta = _dict(row.get('meta'))
    data.setdefault('engine', 'Strata')
    label = _label(meta.get('label'))
    if label and len(label) <= 96:
        data['model_label'] = label
        if quant := re.search(r'\bGSQ-RCO-(?:CHiPS-)?IQ[1-4]_[A-Z]+\b', label, re.I):
            data.setdefault('quant', quant[0])
    state = _dict(row.get('status')).get('value')
    ids = meta.get('gpus')
    if (no_gpu or not isinstance(ids, list) or not 1 <= len(ids) <= 1024
            or not all(type(i) is int and 0 <= i < 1024 for i in ids) or len(set(ids)) != len(ids)):
        ids = []
    if ids and state != 'unloaded':
        data['gpu_count'] = len(ids)
    instance = _text(meta.get('instanceId'))
    if (state != 'loaded' or not instance or url.path != '/v1'
            or url.hostname not in ('127.0.0.1', '::1', 'localhost')):
        return

    def read(route):
        return _http_json(urlunsplit(url._replace(path='/api/' + route)), '')

    native = read('native')
    items = native.get('instances')
    if not isinstance(items, list):
        return
    matches = [x for x in items if isinstance(x, dict) and x.get('id') == instance]
    if len(matches) != 1:
        return
    item = matches[0]
    if (item.get('status') != 'ready' or item.get('phase') == 'unloaded'
            or item.get('apiModelId') != row.get('alias_of', row['id'])):
        return
    metrics = _dict(item.get('metrics'))
    if _dict(metrics.get('live')).get('state') == 'unloaded':
        return
    engine = _dict(metrics.get('engine'))
    for field, value in (('engine_version', item.get('engineVersion') or engine.get('version')),
                         ('control_version', _dict(read('control/status').get('control')).get('version'))):
        if re.fullmatch(r'v?\d+\.\d+\.\d+(?:[-+][a-z0-9.-]+)?', _text(value), re.I):
            data.setdefault(field, value)
    for field, key in (('backend', 'backend'), ('architecture', 'arch'), ('kv', 'kv_global'),
                       ('kv_swa', 'kv_swa'), ('speculative_mode', 'drafting')):
        if re.fullmatch(r'[\w.+-]{1,64}', _text(engine.get(key))):
            data[field] = engine[key]
    for field, key in (('prefix_cache_enabled', 'prefix_cache'), ('mtp', 'mtp'),
                       ('suffix_draft', 'suffix'), ('dflash_enabled', 'dflash')):
        if engine.get(key) in (0, 1):
            data[field] = bool(engine[key])
    for field, value in (('parallel', item.get('parallel')), ('vocab_size', engine.get('vocab'))):
        if type(value) is int and 0 < value <= 10**7:
            data[field] = value
    _minimum(data, 'context', item.get('servedContext'), engine.get('max_context'))
    if not ids or ids != item.get('gpus'):
        return
    static = _dict(metrics.get('hardware_static'))
    hardware = read('hardware')
    cards = hardware.get('gpus')
    if not isinstance(cards, list) or not data.get('backend'):
        return
    bound = []
    for index in ids:
        matches = [c for c in cards if isinstance(c, dict) and c.get('backend') == data['backend']
                   and type(c.get('index')) is int and c['index'] == index]
        if len(matches) != 1:
            return
        bound.append(matches[0])
    cards = bound
    names = [_label(card.get('name')) for card in cards]
    if (not all(names) or len(ids) == 1 and static.get('gpu_name') and static['gpu_name'] != names[0]):
        return
    data.update(gpu=' | '.join(dict.fromkeys(names)), gpu_source='api')
    sizes = [card.get('vramGb') for card in cards]
    if all(type(v) in (int, float) and 0 < v <= 1000000 for v in sizes):
        data['vram_gb'] = sum(sizes)
        if len(set(sizes)) == 1:
            data['vram_per_gpu_gb'] = sizes[0]
    if len(ids) != 1:
        return
    card = cards[0]
    if driver := _label(card.get('driver')):
        data['gpu_driver'] = driver
    live = _dict(read('monitor').get('hardware')).get('gpus')
    if not isinstance(live, list):
        return
    device = card.get('id') or f"{card.get('vendor')}:{ids[0]}"
    samples = [s for s in live if isinstance(s, dict) and s.get('id') == device]
    if len(samples) != 1:
        return
    sample = samples[0]
    for key, field in (('temperatureC', 'gpu_temp_c'), ('utilizationPct', 'gpu_util_pct'),
                       ('powerW', 'gpu_power_w'), ('powerLimitW', 'gpu_power_limit_w'), ('clockMhz', 'gpu_clock_mhz'),
                       ('memoryUsedGb', 'gpu_vram_used_mb')):
        value = sample.get(key)
        if type(value) in (int, float) and 0 <= value <= 100000 and (value or key != 'powerLimitW'):
            data[field] = value * 1024 if key == 'memoryUsedGb' else value
    if _limit(sample.get('pcieGen')) and _limit(sample.get('pcieWidth')):
        data['pcie'] = f"Gen{sample['pcieGen']} x{sample['pcieWidth']}"


def _endpoint_fields(doc, model=None):
    """Only attribute weights and GPU labels to an explicitly identified model."""
    doc = _dict(doc)
    if model and _model_ids(doc) - {model}:
        return {}
    data = {key: value for key, value in doc.items() if key not in WEIGHT_FIELDS and key not in BUILD_FIELDS and key != "gpu"
            and (type(value) in (bool, int, float) or (isinstance(value, str) and value.strip()))}
    if model and any(model == doc.get(k) for k in ("model", "model_id", "model_alias", "id", "name")):
        data.update(_weights(doc))
        if quant := _reported_quant(doc):
            data.setdefault('quant', quant)
        if gpu := _model_gpu(doc):
            data["gpu"] = gpu
        if doc.get('service') == 'qwen4_fast' or doc.get('engine', doc.get('engine_name')) == 'Tarnik':
            mib = doc.get("gpu_vram_total_mb") or doc.get("vram_total_mb")
            if doc.get("memory_type") == "vram" and type(mib) is int and 0 < mib <= 1024_000_000:
                data.setdefault("vram_gb", mib / 1024)
            for field, source in (("quant", "quantization"), ("quant", "track"), ("quant", "backend"), ("kv", "kv_type")):
                if _QUANT.fullmatch(_text(doc.get(source))):
                    data.setdefault(field, _quant(doc[source]))
            for field, source in (('prefill', 'prefill_chunk_size'), ('kv_resident', 'kv_resident_tokens')):
                value = doc.get(source)
                if type(value) is int and 0 <= value <= 10_000_000:
                    data.setdefault(field, value)
            if driver := _label(doc.get('gpu_driver_version')):
                data.setdefault('gpu_driver', driver)
            if type(doc.get('sampling_enabled')) is bool:
                data.setdefault('sampling', doc['sampling_enabled'])
            if doc.get('vision_device') in ('cpu', 'cuda', 'gpu') and doc.get('vision_enabled') is not False:
                data['vision'] = doc['vision_device']
            elif type(doc.get('vision_enabled')) is bool:
                data.setdefault('vision', doc['vision_enabled'])
    return data


def _telemetry(url, api_key, model):
    """Read optional live state for any engine without generating tokens."""
    data = {}
    for path in (url.path[:-3] + "/health", url.path + "/telemetry"):
        doc = _http_json(urlunsplit(url._replace(path=path)), api_key)
        if path.endswith('/health'):
            data['_health'] = doc
        elif isinstance(doc.get('model'), dict):
            continue
        data.update(_endpoint_fields(doc, model))
    data['_telemetry'] = doc
    return data


def _bind_telemetry(url, key, model, result, stamp=None):
    doc = _dict(result.pop('_telemetry', {}))
    for name in BUILD_FIELDS:
        result.pop(name, None)
    if not model or _model_ids(doc) != {model}:
        return
    engine, version = doc.get('engine'), doc.get('engine_version')
    if stamp and version == stamp[0]:
        # The long Tarnik version must agree with both /props and the full commit.
        if (doc.get('engine_name', engine) != 'Tarnik' or engine not in (None, 'Tarnik')
                or doc.get('build_info', version) != version or not valid_build_field('engine_build', doc.get('engine_build'))
                or not doc['engine_build'].startswith(stamp['commit'])):
            return
        engine, version = 'Tarnik', stamp[1]
    if not engine or engine != result.get('engine') or not version or version != result.get('engine_version'):
        return
    for name in BUILD_FIELDS:
        if valid_build_field(name, doc.get(name)) and not (key and key in doc[name]):
            result[name] = doc[name]
    if (result['engine'] != '1CatRT' or not result.get('gpu')
            or result.get('gpu_count') and result.get('prefix_cache_slots') is not None):
        return
    status = _http_json(urlunsplit(url._replace(path=url.path + '/1cat/status')), key)
    devices = status.get('devices')
    if (status.get('schema_version') != '1cat-status/v1' or _dict(status.get('model')).get('served_model_name') != model
            or any(status.get(k) != result[k] for k in ('engine', 'engine_version'))
            or status.get('gpu_name') != result['gpu'] or not isinstance(devices, list) or not 0 < len(devices) <= 1024
            or not all(type(n) is int and n >= 0 for n in devices) or len(set(devices)) != len(devices)
            or result.get('gpu_count', len(devices)) != len(devices)):
        return
    result['gpu_count'] = len(devices)
    slots = _dict(status.get('kv')).get('prefix_state_slots')
    if type(slots) is int and 0 <= slots <= 256:
        result.setdefault('prefix_cache_slots', slots)


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _paths(root, pattern):
    try:
        return sorted(Path(root).glob(pattern))
    except OSError:
        return []


def _listener_address(encoded):
    try:
        raw = bytes.fromhex(encoded)
        if sys.byteorder == "little":
            raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
        return _address(raw)
    except ValueError:
        return None


class _LocalCommand(list):
    def __init__(self, argv, owner):
        super().__init__(argv)
        self.owner = owner


def _local_command(host, port):
    """Read argv only for the unique process owning a matching LISTEN socket."""
    targets = (_address(host),) if host != "localhost" else (_address("127.0.0.1"), _address("::1"))
    if None in targets:
        return []
    inodes = set()
    for net in ("tcp", "tcp6"):
        for row in _read_text(f"/proc/self/net/{net}").splitlines()[1:]:
            columns = row.split()
            if len(columns) < 10 or columns[3] != "0A":
                continue
            address, _, hex_port = columns[1].partition(":")
            if hex_port.upper() != f"{port:04X}" or not (bound := _listener_address(address)):
                continue
            if bound in targets or (bound.is_unspecified and any(target.version == bound.version for target in targets)):
                if columns[9].isdigit() and columns[9] != "0":
                    inodes.add(int(columns[9]))
    if not inodes:
        return []
    owner = None
    matched = set()
    for proc in _paths("/proc", "[0-9]*"):
        if not proc.name.isascii() or not proc.name.isdigit():
            continue
        for fd in _paths(proc / "fd", "[0-9]*"):
            try:
                info = fd.stat()
            except OSError:
                continue
            if stat.S_ISSOCK(info.st_mode) and info.st_ino in inodes:
                if owner is not None and owner != proc:
                    return []
                owner = proc
                matched.add(info.st_ino)
    if owner is None or inodes != matched:
        return []
    argv = _read_text(owner / "cmdline").rstrip("\0").split("\0")
    return _LocalCommand(argv, owner)


def _tarnik_worker(command):
    """Read only a unique native child of the model-bound Rust listener."""
    if not isinstance(command, _LocalCommand) or not command or Path(command[0]).name != 'tarnik-server':
        return {}
    children = {pid for task in _paths(command.owner / 'task', '[0-9]*')
                for pid in _read_text(task / 'children').split() if pid.isdigit()}
    workers = []
    for pid in children:
        child = Path('/proc') / pid
        argv = _read_text(child / 'cmdline').rstrip('\0').split('\0')
        if (Path(argv[0]).name in ('qwen4_fast_iq', 'qwen4_fast', 'qwen4_fast_metal')
                and '--serve-stdin' in argv and f'PPid:\t{command.owner.name}' in _read_text(child / 'status').splitlines()):
            workers.append(_launch(argv))
    if len(workers) != 1:
        return {}
    fields = ('spec', 'drafter', 'vram_reserve_mib', 'expert_profile', 'expert_frac', 'ple_io',
              'ple_prefetch', 'ple_direct_cache', 'thinking_resume', 'draft_tokens', 'kv_resident',
              'sampling', 'kv', 'prefill', 'prefix_cache_slots', 'vision', 'flash_attention', 'cuda_graphs')
    settings = {k: workers[0][k] for k in fields if k in workers[0]}
    for flag, value in _flags(command[1:]):
        if flag == '--thinking-budget' and value.isdigit() and len(value) <= 9:
            settings['reasoning_budget_tokens'] = int(value)
    return settings


def _process_gpu_minors(owner):
    pending = [owner]
    visited = set()
    minors = set()
    # shortcut: open GPU nodes can include idle devices, use compute-process data if active CUDA use must be distinguished.
    while pending:
        proc = pending.pop()
        if proc in visited:
            continue
        visited.add(proc)
        for task in _paths(proc / "task", "[0-9]*"):
            children = _read_text(task / "children").split()
            pending.extend(Path("/proc") / pid for pid in children if re.fullmatch(r"[0-9]+", pid))
        for fd in _paths(proc / "fd", "[0-9]*"):
            try:
                if re.fullmatch(r"/dev/nvidia[0-9]+", str(fd.readlink())):
                    info = fd.stat()
                    if stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == 195:
                        minors.add(os.minor(info.st_rdev))
            except OSError:
                continue
    return minors


def _host_hardware():
    data = {}
    for line in _read_text("/proc/cpuinfo").splitlines():
        key, _, value = line.partition(":")
        if key.strip() in {"model name", "Hardware"} and (cpu := _label(value)):
            data["cpu"] = cpu
            break
    if count := os.cpu_count():
        data["cpu_count"] = count
    match = re.search(r"^MemTotal:\s*([0-9]+)\s+kB\b", _read_text("/proc/meminfo"), re.M)
    if match:
        data["ram_gb"] = round(int(match[1]) / 1024**2, 2)
    dmi = Path("/sys/class/dmi/id")
    board = [_label(_read_text(dmi / name)) for name in ("board_vendor", "board_name")]
    board = [value for value in board if value.lower() not in {"", "default string", "to be filled by o.e.m.", "not specified", "none"}]
    if board:
        data["board"] = " ".join(dict.fromkeys(board))
    disks = []
    for disk in _paths("/sys/block", "*"):
        if re.fullmatch(r"nvme\d+n\d+", disk.name):
            kind = "NVMe"
        elif re.fullmatch(r"sd[a-z]+", disk.name):
            rotation = _read_text(disk / "queue/rotational").strip()
            kind = {"0": "SSD", "1": "HDD"}.get(rotation, "Disk")
        elif re.fullmatch(r"mmcblk\d+", disk.name):
            kind = "MMC"
        else:
            continue
        model = _label(_read_text(disk / "device/model"))
        sectors = _limit(_read_text(disk / "size").strip())
        size = f"{sectors * 512 / 10**9:.0f} GB" if sectors else ""
        disks.append(" ".join(filter(None, (kind, model, size))))
    if disks:
        data["storage"] = " | ".join(disks)
    return data


class _NvmlMemory(ctypes.Structure):
    _fields_ = [(field, ctypes.c_ulonglong) for field in ("total", "free", "used")]


def _nvml_gpus():
    try:
        lib = ctypes.CDLL("libnvidia-ml.so.1")
        if lib.nvmlInit_v2() != 0:
            return []
    except (OSError, AttributeError):
        return []

    def read(symbol, output, *args):
        fn = getattr(lib, symbol, None)
        return output if fn is not None and fn(*args, ctypes.byref(output)) == 0 else None

    def string(symbol, *args):
        buffer = ctypes.create_string_buffer(128)
        fn = getattr(lib, symbol, None)
        if fn is not None and fn(*args, buffer, ctypes.c_uint(len(buffer))) == 0:
            return _label(buffer.value.decode(errors="replace"))
        return ""

    cards = []
    try:
        count = read("nvmlDeviceGetCount_v2", ctypes.c_uint())
        driver = string("nvmlSystemGetDriverVersion")
        for index in range(count.value if count is not None else 0):
            handle = read("nvmlDeviceGetHandleByIndex_v2", ctypes.c_void_p(), ctypes.c_uint(index))
            if handle is None:
                continue
            card = {"index": index, "name": string("nvmlDeviceGetName", handle) or "NVIDIA GPU", "driver": driver}
            minor = read("nvmlDeviceGetMinorNumber", ctypes.c_uint(), handle)
            if minor is not None:
                card["minor"] = minor.value
            memory = read("nvmlDeviceGetMemoryInfo", _NvmlMemory(), handle)
            if memory is not None and memory.total:
                card["memory"] = memory.total
            for key, symbol in (("power", "PowerManagementLimit"), ("generation", "CurrPcieLinkGeneration"),
                                ("width", "CurrPcieLinkWidth"), ("max_generation", "MaxPcieLinkGeneration"),
                                ("max_width", "MaxPcieLinkWidth")):
                value = read("nvmlDeviceGet" + symbol, ctypes.c_uint(), handle)
                if value is not None and value.value:
                    card[key] = value.value / 1000 if key == "power" else value.value
            cards.append(card)
    finally:
        if shutdown := getattr(lib, "nvmlShutdown", None):
            shutdown()
    return cards


def _pci_names(identifiers):
    if not identifiers:
        return {}
    names = {}
    for location in ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids"):
        catalog = _read_text(location)
        if catalog:
            break
    vendor = ""
    for line in catalog.splitlines():
        if match := re.match(r"^([0-9a-f]{4})\s+", line):
            vendor = match[1]
        elif match := re.match(r"^\t([0-9a-f]{4})\s+(.+)$", line):
            key = (vendor, match[1])
            if key in identifiers and (name := _label(match[2])):
                names[key] = name
    return names


def _drm_gpus(skip_nvidia):
    devices = {}
    for path in _paths("/sys/class/drm", "card[0-9]*"):
        if not re.fullmatch(r"card\d+", path.name):
            continue
        device = path / "device"
        vendor = _read_text(device / "vendor").strip().removeprefix("0x")
        chip = _read_text(device / "device").strip().removeprefix("0x")
        if not re.fullmatch(r"[0-9a-f]{4}", vendor) or (skip_nvidia and vendor == "10de"):
            continue
        devices[device] = (vendor, chip)
    names = _pci_names(set(devices.values()))
    cards = []
    for device, (vendor, chip) in devices.items():
        brand = {"1002": "AMD", "8086": "Intel", "10de": "NVIDIA"}.get(vendor, "PCI")
        name = _label(_read_text(device / "product_name")) or names.get((vendor, chip)) or (
            f"{brand} GPU {chip}" if re.fullmatch(r"[0-9a-f]{4}", chip) else f"{brand} GPU"
        )
        card = {"name": name}
        try:
            driver = (device / "driver").readlink().name
        except OSError:
            driver = ""
        if driver := _label(driver):
            card["driver"] = driver
        for field, filename in (("memory", "mem_info_vram_total"), ("width", "current_link_width"),
                                ("max_width", "max_link_width")):
            if number := _limit(_read_text(device / filename).strip()):
                card[field] = number
        for field, filename in (("generation", "current_link_speed"), ("max_generation", "max_link_speed")):
            rate = _read_text(device / filename).split()
            if rate and (speed := _number(rate[0])) in (2.5, 5, 8, 16, 32, 64, 128):
                card[field] = (2.5, 5, 8, 16, 32, 64, 128).index(speed) + 1
        for monitor in _paths(device / "hwmon", "hwmon*"):
            if power := _limit(_read_text(monitor / "power1_cap").strip()):
                card["power"] = power / 10**6
                break
        cards.append(card)
    return cards


def strata_gpu_index(url, model, key):
    # The gateway need not open the GPU. Verify the active model again before sampling a local device.
    if url.hostname not in ('127.0.0.1', '::1', 'localhost') or url.path != '/v1':
        return None
    selected = _api(url, key, model).get('_strata')
    if not selected:
        return None
    info = {}
    _strata(url, selected, info, False)
    if info.get('backend') == 'cuda' and info.get('gpu_count') == 1 and info.get('gpu_source') == 'api':
        index, = selected['meta']['gpus']
        if any(c.get('index') == index and c.get('name') == info['gpu'] for c in _nvml_gpus()):
            return index
    return None


def local_gpu_index(host, port):
    """Never use a browser-supplied GPU label to select a sampling device."""
    command = _local_command(host, port)
    if not isinstance(command, _LocalCommand):
        return None
    minors = _process_gpu_minors(command.owner)
    if len(minors) != 1:
        return None
    matches = [c["index"] for c in _nvml_gpus() if c.get("minor") in minors]
    return matches[0] if len(matches) == 1 else None


def _gpu_hardware(minors):
    if not minors:
        return {}
    cards = [card for card in _nvml_gpus() if card.get("minor") in minors]
    if len(cards) != len(minors) or {c["minor"] for c in cards} != minors:
        return {}
    data = {"gpu": " | ".join(dict.fromkeys(c["name"] for c in cards)),
            "gpu_count": len(cards), "gpu_source": "process"}
    sizes = [card.get("memory") for card in cards]
    if all(sizes):
        data["vram_gb"] = round(sum(sizes) / 1024**3, 2)
    if len(cards) > 1 and any(sizes):
        data["vram_per_gpu_gb"] = " | ".join(f"{size / 1024**3:g}" if size else "?" for size in sizes)
    drivers = sorted({card["driver"] for card in cards if card.get("driver")})
    if drivers:
        data["gpu_driver"] = " | ".join(drivers)
    powers = [card.get("power") for card in cards]
    if all(powers):
        data["gpu_power_limit_w"] = round(sum(powers), 2)
    links = []
    for card in cards:
        gen, width = card.get("generation"), card.get("width")
        max_gen, max_width = card.get("max_generation"), card.get("max_width")
        link = f"Gen{gen} x{width}" if gen and width else ""
        if gen in (1, 2, 3, 4, 5) and width:
            rate = (2.5, 5, 8, 16, 32)[gen - 1] * (0.8 if gen < 3 else 128 / 130)
            bandwidth = round(rate * width / 8, 2)
            link += f" ({bandwidth:g} GB/s)"
            if len(cards) == 1:
                data["pcie_gb_s"] = bandwidth
        if max_gen and max_width and (gen, width) != (max_gen, max_width):
            link = f"{link} (max Gen{max_gen} x{max_width})" if link else f"max Gen{max_gen} x{max_width}"
        links.append(link)
    if any(links):
        data["pcie"] = " | ".join(link or "?" for link in links)
    return data


def probe(config, warnings=None):
    """Return whitelisted scalars. Memory is in GiB and PCIe bandwidth is per direction."""
    result = {}
    url, port = _endpoint(config.get("endpoint"))
    model = _text(config.get("model"))
    api_key = _text(config.get("api_key"))
    if url is not None and config.get("minimal_telemetry") is True:
        return _api(url, api_key, model, warnings, config.get("model_response"), minimal=True)
    hardware = {}
    explicit = _launch(_command(config.get("engine_args")))
    api_limit = None
    if url is not None:
        host = url.hostname.lower().rstrip(".")
        local_host = _is_local(host)
        if local_host:
            result.update(_host_hardware())
            command = _local_command(host, port)
            if config.get("no_gpu") is not True:
                minors = _process_gpu_minors(command.owner) if isinstance(command, _LocalCommand) else set()
                hardware = _gpu_hardware(minors)
            local = _launch(command)
            if not explicit or (
                explicit["engine"] == local.get("engine")
                and (not explicit.get("engine_variant") or not local.get("engine_variant")
                     or explicit["engine_variant"] == local["engine_variant"])
            ):
                result.update(local)
        _minimum(result, "context", explicit.pop("context", None))
        result.update(explicit)
        if "model_response" in config:
            api = _api(url, api_key, model, warnings, response=_dict(config["model_response"]))
        else:
            api = _api(url, api_key, model, warnings)
        # The local interactive scan already reads both endpoints within its time budget.
        scan = local_host and (warnings is not None or config.get('verify_inventory'))
        target = model or api.get("model")
        instance = api.get("model_alias", target)
        extra = {} if scan else _telemetry(url, api_key, instance)
        if scan and config.get('verify_inventory'):
            extra, _ = _endpoint_inventory(url, api_key, instance)
        elif warnings is not None:
            extra.update(_capabilities(url, api_key, target, scan_endpoints=scan, station=config.get("station", False),
                                       instance=instance))
        card = api.pop('_card', None)
        if card:
            _service_fields(url, api_key, card, extra, api, scan, config.get('no_gpu') is True)
        selected = api.pop('_strata', None)
        if selected and all(_text(d.get('engine')).lower() in ('', 'strata') for d in (api, extra, result)):
            _strata(url, selected, api, config.get('no_gpu') is True)
        api_limit = api.pop('context', None)
        _minimum(result, 'context', api_limit)
        # A desktop gateway or host inventory can include devices outside the selected model.
        if (selected and _dict(selected.get('meta')).get('instanceId')) or api.get('gpu_source') == 'api':
            hardware = {}
        # Prefer a model-bound GPU to an unassociated inventory of all installed devices.
        gpu = api.get("gpu") or _label(extra.get("gpu"))
        if gpu and result.get("gpu_source") != "process":
            result.update(gpu=gpu, gpu_source="api")
        extra.pop("gpu_source", None)
        stamp = api.pop('_tarnik_stamp', None)
        if local_host and stamp and _model_ids(_dict(extra.get('_telemetry'))) == {instance}:
            extra = _tarnik_worker(command) | extra
        if isinstance(extra.get('vision'), str) and isinstance(api.get('vision'), bool):
            api.pop('vision')
        result = extra | api | result
        if local_host and instance and not scan and not result.get('quant'):
            for path in ('/api/ps', '/api/tags'):
                doc = _http_json(urlunsplit(url._replace(path=url.path[:-3] + path)), api_key)
                if quant := _model_record(doc, instance).get('quant'):
                    result['quant'] = quant
                    break
        if hardware and result.get("gpu_count", hardware["gpu_count"]) == hardware["gpu_count"]:
            result = hardware | result
        _bind_telemetry(url, api_key, instance, result, stamp)
    else:
        result.update(explicit)
    if model:
        result.pop("model", None)
        if safe_model := _model_id(model):
            result["model"] = safe_model
    if "quant" not in result and (quant := _quant(result.get("model"))):
        result["quant"] = quant
    _minimum(result, "context", config.get("context"))
    metadata = _dict(config.get("metadata"))
    output = {}
    for field in FIELDS:
        for value in (metadata.get(field), result.get(field)):
            if field in BUILD_FIELDS and not valid_build_field(field, value):
                continue
            if field in WEIGHT_FIELDS and not valid_weight(field, value):
                continue
            if isinstance(value, str):
                safe = _model_id(value) if field == "model" else _label(
                    re.sub(r"(?<=\d) GB/s(?=\)|$)", " GBs", value) if field == "pcie" else value
                )
                if not safe or (api_key and (api_key == value or len(api_key) >= 8 and api_key in value)):
                    continue
            elif type(value) not in (bool, int, float) or type(value) is float and not math.isfinite(value):
                continue
            output[field] = value.strip() if isinstance(value, str) else value
            break
    if api_limit:
        _minimum(output, "context", api_limit)
    if (output.get("gpu_source") not in ("api", "process") or not output.get("gpu")
            or url is not None and output["gpu"] != result.get("gpu")):
        output.pop("gpu_source", None)
    return output
