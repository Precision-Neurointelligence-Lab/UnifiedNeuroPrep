"""Optional provider-neutral Q&A; project inspection and execution stay local."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
import sys
from urllib import error, parse, request

from .inventory import Session, write_index
from .project import Project
from .workflow import make_plan, submit


PUBLIC_GUIDE = (
    "UnifiedNeuroPrep is a local-first BIDS preprocessing CLI. Its commands are doctor (read-only install "
    "self-check, run first), inventory, plan, run, qc and dicom. "
    "Current routes: sMRI (fMRIPrep anatomy-only), resting fMRI (fMRIPrep), DWI (QSIPrep and optional QSIRecon), "
    "sensor-level EEG (MNE filtering and band power), and FLAIR/WMH (LST-AI). "
    "The CLI checks CPU, memory, inputs and tools, then runs ready routes sequentially, or as Slurm job arrays with "
    "automatic retries when Slurm is available. "
    "Native reports, derivatives, logs and QC metrics need review by a researcher."
)
SYSTEM_GUIDE = ("Answer in the user's language. Use this public guide; do not invent completed processing or QC results. "
                "For project-specific status, tell the user to run /plan locally. " + PUBLIC_GUIDE)
VISION_GUIDE = ("Answer in the user's language. Review only the supplied QC figures. "
                "Describe visible evidence and uncertainty, reference each figure by its supplied label, "
                "and recommend researcher review. Do not diagnose or claim automatic QC validity. " + PUBLIC_GUIDE)
AGENT_GUIDE = ("Choose one local workflow action for the user's latest request. Return only a JSON object "
               "with keys action and answer. action must be one of answer, inventory, plan, run_all, job_status, qc, package. "
               "Choose run_all only for an explicit request to process data; it includes QC collection and local "
               "packaging. Choose package only for an explicit request to package existing outputs. Choose plan "
               "for readiness questions, inventory for input summaries, job_status for progress or results of a "
               "local processing job, and qc for existing QC evidence. "
               "For setup questions, ambiguous requests, or anything else choose answer and give a short helpful "
               "answer. Never invent a completed run, execute code, or include shell commands in the action. "
               "No project paths or study data are provided to you. " + PUBLIC_GUIDE)
AGENT_ACTIONS = frozenset(("answer", "inventory", "plan", "run_all", "job_status", "qc", "package"))
PROVIDERS = ("openai", "openai-compatible", "anthropic", "gemini", "ollama")
DEFAULT_URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "ollama": "http://127.0.0.1:11434/api/chat",
}
KEY_ENVS = {"openai": "OPENAI_API_KEY", "openai-compatible": "UNIFIEDNEUROPREP_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


@dataclass(frozen=True)
class ChatProvider:
    name: str
    model: str
    url: str
    key: str = ""


def provider_from_settings(name: str | None, model: str | None,
                           url: str | None = None, key: str | None = None) -> ChatProvider:
    name = (name or os.environ.get("UNIFIEDNEUROPREP_PROVIDER") or "").lower().strip()
    model = (model or os.environ.get("UNIFIEDNEUROPREP_MODEL") or "").strip()
    if name not in PROVIDERS:
        raise ValueError("select --provider: " + ", ".join(PROVIDERS))
    if not model:
        raise ValueError("select --model or set UNIFIEDNEUROPREP_MODEL")
    url = url or os.environ.get("UNIFIEDNEUROPREP_API_URL") or DEFAULT_URLS.get(name, "")
    if name == "openai-compatible" and not url:
        raise ValueError("openai-compatible needs --api-url or UNIFIEDNEUROPREP_API_URL")
    if name == "gemini":
        url = url.replace("{model}", parse.quote(model.removeprefix("models/"), safe="-_."))
    parts = parse.urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError("API URL must use HTTPS; local loopback services may use HTTP")
    if parts.username or parts.password or parts.fragment:
        raise ValueError("API URL may not contain credentials or a fragment")
    key = key or os.environ.get("UNIFIEDNEUROPREP_API_KEY") or os.environ.get(KEY_ENVS.get(name, ""), "")
    if name != "ollama" and not key and not local:
        raise ValueError(f"{name} needs an API key in {KEY_ENVS[name]} or UNIFIEDNEUROPREP_API_KEY")
    return ChatProvider(name, model, url, key)


def _request_parts(question: str, history: list[dict[str, str]], provider: ChatProvider,
                   images: list[tuple[str, str, str]] | None = None,
                   guide: str | None = None, history_limit: int = 12):
    """Send images only when an explicit caller supplies selected QC figures."""
    turns = [*history[-history_limit:], {"role": "user", "content": question}]
    headers = {"Content-Type": "application/json"}
    guide = guide or (VISION_GUIDE if images else SYSTEM_GUIDE)
    if provider.name in ("openai", "openai-compatible"):
        if provider.key:
            headers["Authorization"] = "Bearer " + provider.key
        if images:
            turns[-1] = {"role": "user", "content": [
                {"type": "text", "text": question},
                *(part for label, mime, encoded in images for part in (
                    {"type": "text", "text": f"QC figure: {label}"},
                    {"type": "image_url", "image_url": {
                        "url": f"data:{mime};base64,{encoded}", "detail": "low"}}))]}
        payload = {"model": provider.model, "messages": [
            {"role": "system", "content": guide}, *turns]}
    elif provider.name == "anthropic":
        headers.update({"x-api-key": provider.key, "anthropic-version": "2023-06-01"})
        if images:
            turns[-1] = {"role": "user", "content": [
                {"type": "text", "text": question},
                *(part for label, mime, encoded in images for part in (
                    {"type": "text", "text": f"QC figure: {label}"},
                    {"type": "image", "source": {"type": "base64", "media_type": mime,
                                                 "data": encoded}}))]}
        payload = {"model": provider.model, "max_tokens": 1024,
                   "system": guide, "messages": turns}
    elif provider.name == "gemini":
        headers["x-goog-api-key"] = provider.key
        payload = {"systemInstruction": {"parts": [{"text": guide}]},
                   "contents": [{"role": "model" if turn["role"] == "assistant" else "user",
                                 "parts": [{"text": turn["content"]}]} for turn in turns]}
        if images:
            payload["contents"][-1]["parts"].extend(
                part for label, mime, encoded in images for part in (
                    {"text": f"QC figure: {label}"},
                    {"inlineData": {"mimeType": mime, "data": encoded}}))
    else:
        if images:
            labels = "\n".join(f"QC figure {index}: {label}" for index, (label, _, _) in enumerate(images, 1))
            turns[-1] = {"role": "user", "content": question + "\n" + labels,
                         "images": [encoded for _, _, encoded in images]}
        payload = {"model": provider.model, "stream": False, "messages": [
            {"role": "system", "content": guide}, *turns]}
    return headers, payload


def request_timeout(provider: ChatProvider) -> float:
    """Seconds to wait for one model reply: local Ollama models (first load, CPU) need longer than APIs."""
    value = os.environ.get("UNIFIEDNEUROPREP_LLM_TIMEOUT", "")
    try:
        return max(5.0, float(value)) if value else (300.0 if provider.name == "ollama" else 120.0)
    except ValueError:
        return 300.0 if provider.name == "ollama" else 120.0


def _answer(question: str, history: list[dict[str, str]], provider: ChatProvider,
            images: list[tuple[str, str, str]] | None = None,
            guide: str | None = None, history_limit: int = 12) -> str:
    headers, payload = _request_parts(question, history, provider, images, guide, history_limit)
    req = request.Request(provider.url, data=json.dumps(payload).encode("utf-8"),
                          headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=request_timeout(provider)) as response:
            data = json.load(response)
    except error.HTTPError as exc:
        raise ValueError(f"API request failed (HTTP {exc.code}); check provider, model, key and endpoint") from exc
    except error.URLError as exc:
        raise ValueError(f"API endpoint unavailable: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ValueError(f"the model did not answer within {request_timeout(provider):g} s; a local model may need more "
                         "time (set UNIFIEDNEUROPREP_LLM_TIMEOUT)") from exc
    if provider.name in ("openai", "openai-compatible"):
        choices = data.get("choices") or []
        result = choices[0].get("message", {}).get("content", "") if choices else ""
        if isinstance(result, list):
            result = "\n".join(part.get("text", "") for part in result if isinstance(part, dict))
    elif provider.name == "anthropic":
        result = "\n".join(part.get("text", "") for part in data.get("content", [])
                           if part.get("type") == "text")
    elif provider.name == "gemini":
        candidates = data.get("candidates") or []
        result = "\n".join(part.get("text", "") for part in
                           (candidates[0].get("content", {}).get("parts", []) if candidates else []))
    else:
        result = data.get("message", {}).get("content", "")
    if not isinstance(result, str) or not result.strip():
        raise ValueError("API returned no text answer")
    return result.strip()


def agent_decision(question: str, provider: ChatProvider) -> tuple[str, str]:
    """Ask a provider to select one allowlisted local action without sending project data."""
    raw = _answer(question, [], provider, guide=AGENT_GUIDE)
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("\n", 1)[0].strip()
    try:
        choice = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("AI agent returned an invalid action; no local action was run") from exc
    if not isinstance(choice, dict) or choice.get("action") not in AGENT_ACTIONS or not isinstance(
            choice.get("answer"), str):
        raise ValueError("AI agent returned an unsupported action; no local action was run")
    return choice["action"], (choice["answer"].strip() or "I can help with this local workflow.")[:2000]


def chat_session(project: Project | None, rows: list[Session], repo: Path,
                 provider_name: str | None, model: str | None,
                 ask: str | None = None, api_url: str | None = None) -> int:
    provider = provider_from_settings(provider_name, model, api_url)
    history: list[dict[str, str]] = []
    if ask:
        print(_answer(ask, history, provider))
        return 0
    print(f"UnifiedNeuroPrep Q&A ({provider.name}). Use /inventory, /plan, /run, /qc, /help, /exit.")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/exit", "/quit"):
            return 0
        if line == "/help":
            print("Questions use the selected provider. /inventory, /plan, /run and /qc execute locally when a project file is supplied; project results are not sent to the API.")
            continue
        if line in ("/inventory", "/plan", "/run", "/qc") and project is None:
            print("Supply a project.toml when starting chat to use this local command.")
            continue
        if line == "/inventory":
            path = project.output / "metadata" / "sessions.csv"
            write_index(project, rows, path)
            print(f"{len(rows)} sessions -> {path}")
            continue
        if line == "/plan":
            from .processing_log import log_plan
            stages = make_plan(project, rows, repo)
            for stage in stages:
                print(f"{stage.modality:6} {stage.status:7} {stage.sessions:5} sessions {stage.reason}")
            log_plan(project, stages)
            continue
        if line == "/qc":
            from .qc import write_qc
            path, summary = write_qc(project)
            for route in summary["routes"]:
                print(f"{route['modality']:6} {route['attention']}")
            print(f"QC evidence index -> {path}")
            from .processing_log import log_qc
            log_qc(project, path, summary)
            continue
        if line == "/run":
            from .processing_log import log_plan
            stages = make_plan(project, rows, repo)
            log_plan(project, stages)
            write_index(project, rows, project.output / "metadata" / "sessions.csv")
            submit(project, stages)
            continue
        if line.startswith("/"):
            print("Unknown command. Use /help.", file=sys.stderr)
            continue
        answer = _answer(line, history, provider)
        print("assistant> " + answer)
        history.extend([{"role": "user", "content": line}, {"role": "assistant", "content": answer}])
