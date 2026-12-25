# shellcheck shell=sh
# Sourced by tools/ci/pre-push.sh. Every `uv run --with <pkg>` in the gate asks the package index for the newest
# version first, and with the network down each such call blocks about 45 s before it fails (measured 2026-12-01:
# 47 s with a cold cache, 45 s with a warm one, 1 s with --offline). The gate makes several of them and only Tier 0
# has a time limit, so a dropped connection stalled it for minutes. When the index is unreachable, run uv offline
# from its cache. With the network up, nothing changes.
if ! curl -sSI -o /dev/null --max-time "${GESTALT_UV_PROBE_S:-3}" https://pypi.org/simple/ 2>/dev/null; then
  export UV_OFFLINE=1
  echo "gestalt: package index unreachable -- running uv offline from its cache" >&2
fi
# The same for model files (2026-12-13). The retrieval ratchet loads the cached stella embedder and Qwen3 reranker, and with
# the network blackholed each Hugging Face revision lookup waits out its timeout: an online-mode load of the reranker ran past
# 200 s against 23 s with HF_HUB_OFFLINE=1, so the first search hit the runner's 300 s stall guard. When the model hub is
# unreachable, load from the local cache. A model missing from the cache then fails fast, and the ratchet logs a harness error.
if ! curl -sSI -o /dev/null --max-time "${GESTALT_UV_PROBE_S:-3}" https://huggingface.co/api/models 2>/dev/null; then
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
  echo "gestalt: model hub unreachable -- loading models from the local Hugging Face cache" >&2
fi
