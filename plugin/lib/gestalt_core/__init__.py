"""Shared core for the gestalt tools: paths, environment, database, embedding, markdown, file and process helpers.

Every module is stdlib only at import time. embed.py imports sentence-transformers inside load_model(), so importing this package never imports torch.
Scripts reach it with `sys.path.insert(0, <tools dir>)` and `from gestalt_core import paths`. Design: knowledge/<kb-entry>.md.
"""
