"""The one embedding-model loader, used by the MCP server, the Graphiti shim and the index builder.

The model never loads at import time. sentence-transformers and torch are imported inside load_model, so a hook that imports this package stays torch-free.
`cfg` is a profile module (gestalt_embed_config). The pins live there: the weights by revision and the remote modelling code by commit.
"""


def init_kwargs(cfg, device: str | None = None) -> dict:
    """Keyword arguments for SentenceTransformer(cfg.MODEL_NAME, ...). `device` is passed only when it is a non-empty string, so None lets the library pick."""
    kw = {"revision": cfg.MODEL_REVISION, "trust_remote_code": getattr(cfg, "TRUST_REMOTE_CODE", True)}
    if device:
        kw["device"] = device
    for key, attr in (("model_kwargs", "MODEL_KWARGS"), ("tokenizer_kwargs", "TOKENIZER_KWARGS"), ("config_kwargs", "CONFIG_KWARGS")):
        val = getattr(cfg, attr, None)
        if val:
            kw[key] = dict(val)
    return kw


def load_model(cfg, device: str | None = None, sentence_transformer=None):
    """Load the profile's model. Runs cfg.before_load() first and cfg.after_load(model) after, when the profile defines them.

    `sentence_transformer` is the class to call. Leave it None to import the real one, or pass a stand-in from a test."""
    if sentence_transformer is None:
        from sentence_transformers import SentenceTransformer as sentence_transformer
    if hasattr(cfg, "before_load"):
        cfg.before_load()
    model = sentence_transformer(cfg.MODEL_NAME, **init_kwargs(cfg, device))
    if hasattr(cfg, "after_load"):
        cfg.after_load(model)
    return model
