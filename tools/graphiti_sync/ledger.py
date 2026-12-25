#!/usr/bin/env python3
"""The sync ledger, split out of the shell script's heredocs (roadmap L6, 2026-10-06).

Shape, unchanged so old state files load: {slug: sha1-of-file, "#chunks": {chunk-name: sha1-of-chunk-content}}.
"#chunks" says a chunk was ACKNOWLEDGED by Graphiti's POST (queued). "#landed_text" {chunk-name: sha1} says the graph was later
SEEN to hold an episode of that name with that text. A chunk is pending when "#chunks" holds a hash that "#landed_text" does not, and
`reconcile --resend` sends it again, so a refused, timed-out or restarted episode is late and never lost. "#tries" {name: [n, ts]}
spaces the attempts: 15 minutes, doubling to a day, without end. An attempt counts when Graphiti answered it.
A ledger without "#landed_text" was marked in "#landed" by name alone, so an older version of a chunk counted as landed. The first
reconcile checks all of it again and puts what is missing in "#held", a backlog that is sent only with --backlog, because it is
hours of GPU time. "#landed" is left as it was and never read. A build from before this change writes its marks there, so after a
rollback and a second release they are not taken for marks checked by text (round 22, OPERATOR 4).
A name that its entry no longer has (fewer chunks after an edit, or a deleted file) is dropped by `forget`, or "#held" would never empty.

The shell script holds an flock on $STATE_DIR/graphiti-sync.lock for the whole run. This module never takes
that lock itself. Every write is a temp file in the same directory followed by os.replace.

Commands (python3 -m graphiti_sync.ledger <cmd>, run with tools/ on PYTHONPATH):
  check STATE                       exit 0 when readable or missing, exit 4 with a message when corrupt
  plan STATE KNOWLEDGE SLUG FORCE   print "slug<TAB>sha" per entry that passes the file gate
  chunkstate STATE                  print the "#chunks" map as JSON
  record STATE MANIFEST             read one payload JSON on stdin, record its chunk (the per-chunk ack write)
  tried STATE                       read one payload JSON on stdin, note one attempt for its chunk
  forget STATE MANIFEST NAMES       drop the NAMES (one per line) that MANIFEST, the entry's current plan, does not hold
  commit STATE SYNCED CHUNKS        merge slug hashes and chunk hashes from two TSV files
  mark-synced STATE MANIFEST NAMES  record the planned hash of NAMES without sending
  reconcile STATE [--dry-run] [--resend] [--backlog] [--max=N] [S ...]   ask the graph which pending chunks landed; print the
                                    missing ones, and with --resend "resend<TAB>name" for those due now, N entries at most
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time

EXIT_CORRUPT = 4
EXIT_UNREACHABLE = 5
LANDED = "#landed_text"
PART_HEAD = re.compile(r"\A# [^\n]*\(part \d+/\d+\)\n\n")  # the sync puts it before part 2 and later; the hash leaves it out


class LedgerError(Exception):
    pass


class GraphError(LedgerError):
    """The graph could not be queried from this node. The ledger is fine and must stay untouched."""


def load(path):
    """A missing file is a normal first run. Anything else that is not a JSON object is a hard error."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise LedgerError("ledger %s is unreadable: %s" % (path, e))
    try:
        state = json.loads(raw)
    except ValueError as e:
        raise LedgerError("ledger %s is not valid JSON (%s). Nothing was sent. Restore it from a backup or move it aside "
                          "to start a first run." % (path, e))
    if not isinstance(state, dict):
        raise LedgerError("ledger %s is not a JSON object. Nothing was sent." % path)
    for k in ("#chunks", LANDED, "#held", "#tries"):
        if k in state and not isinstance(state[k], dict):
            raise LedgerError("ledger %s has a malformed %s key. Nothing was sent." % (path, k))
    return state


def save(path, state):
    """Atomic: the old file stays intact until os.replace succeeds."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_manifest(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            line = line.rstrip("\n")
            if line:
                n, h = line.split("\t", 1)
                out[n] = h
    except FileNotFoundError:
        pass
    return out


def plan(state, knowledge_dir, slug_arg="", force_all=False):
    if not os.path.isdir(knowledge_dir):
        return []
    files = sorted(f for f in os.listdir(knowledge_dir) if f.endswith(".md"))
    if slug_arg:
        files = [f for f in files if f == slug_arg + ".md"]
    out = []
    for fname in files:
        slug = fname[:-3]
        with open(os.path.join(knowledge_dir, fname), "rb") as fh:
            sha = hashlib.sha1(fh.read()).hexdigest()
        if slug_arg or force_all or state.get(slug) != sha:
            out.append((slug, sha))
    return out


def chunk_map(state):
    """The "#chunks" map. A ledger that starts here has only marks checked by text."""
    if "#chunks" not in state:
        state[LANDED] = {}
    return state.setdefault("#chunks", {})


def record_chunk(path, name, sha):
    """Called at the moment a chunk's POST is acknowledged (B-04), so a later failure never re-sends it."""
    state = load(path)
    chunk_map(state)[name] = sha
    save(path, state)


def tried(path, name, now):
    """Graphiti answered an attempt to send this chunk again, so its next one waits longer. A run that never reached it notes nothing."""
    state = load(path)
    tries = state.setdefault("#tries", {})
    k = tries.get(name, (0, 0))[0]
    tries[name] = [k + 1, int(now + min(900 * 2 ** min(k, 7), 86400))]
    save(path, state)


def forget(path, names, planned):
    """Drop the names that the entry's current plan does not hold. Their text went with an edit, so nothing can send them again."""
    state, gone = load(path), sorted(set(names) - set(planned))
    for k in ("#chunks", "#held", "#tries"):
        for n in gone:
            state.get(k, {}).pop(n, None)
    if not planned:  # the entry's file is gone. Without its file hash, the entry is planned again when the file comes back
        for n in gone:
            state.pop(n.split("#", 1)[0].removeprefix("kb-"), None)
    if gone:
        save(path, state)
    return gone


def commit(path, synced_lines, chunk_lines):
    state = load(path)
    for line in synced_lines:
        line = line.rstrip("\n")
        if line:
            slug, sha = line.split("\t", 1)
            state[slug] = sha
    chunks = chunk_map(state)
    for line in chunk_lines:
        line = line.rstrip("\n")
        if line:
            n, h = line.split("\t", 1)
            chunks[n] = h
    save(path, state)


def pending(state, slugs=()):
    """name -> sha for chunks acknowledged but not seen in the graph, optionally limited to entries."""
    landed = state.get(LANDED, {})
    out = {}
    for n, h in state.get("#chunks", {}).items():
        if landed.get(n) == h:
            continue
        if slugs:
            base = n.split("#", 1)[0]
            if base not in {"kb-" + s for s in slugs}:
                continue
        out[n] = h
    return out


def graph_chunks(names, cli=None, graph=None):
    """{(name, sha1 of the chunk text)} for every episode the graph holds under NAMES, old versions included. Raises LedgerError when the graph cannot be queried."""
    cli = shlex.split(cli if cli is not None else os.environ.get("GESTALT_FALKORDB_CLI", "docker exec gestalt-falkordb redis-cli"))
    graph = graph or os.environ.get("GESTALT_GRAPH", "gestalt")
    if not cli:
        raise GraphError("GESTALT_FALKORDB_CLI is empty")
    found, names = set(), sorted(names)
    for i in range(0, len(names), 100):
        batch = names[i:i + 100]
        q = "MATCH (e:Episodic) WHERE e.name IN %s RETURN e.name, e.content" % json.dumps(batch)
        try:
            tail = ["--json", "GRAPH.RO_QUERY", graph, q]  # a read: reconcile never writes to the graph
            # Over ssh the remote shell parses the command line again, so the Cypher's parentheses and quotes
            # must be quoted for it (found 2026-10-06: the documented ssh form died with a bash syntax error).
            argv = [*cli, *(shlex.quote(t) for t in tail)] if os.path.basename(cli[0]) == "ssh" else [*cli, *tail]
            r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                raise GraphError("graph command exited %d: %s" % (r.returncode, (r.stderr or r.stdout).strip()[:200]))
            rows = json.loads(r.stdout)[1]
            found.update((r_[0], hashlib.sha1(PART_HEAD.sub("", r_[1] or "").encode()).hexdigest()) for r_ in rows if r_)
        except GraphError:
            raise
        except Exception as e:
            raise GraphError("graph query failed: %s" % e)
    return found


def reconcile(path, slugs=(), dry_run=False, cli=None):
    """Returns (landed_names, missing_names). Changes the ledger only when the graph answered and not dry_run."""
    state = load(path)
    by_name = bool(state.get("#chunks")) and LANDED not in state
    pend = pending(state, () if by_name else slugs)
    if not pend:
        return [], []
    present = graph_chunks(pend, cli)
    landed = sorted(n for n in pend if (n, pend[n]) in present)
    missing = sorted(set(pend) - set(landed))
    if by_name:
        state.update({LANDED: {}, "#held": {n: pend[n] for n in missing}})
    for n in landed:
        state.setdefault(LANDED, {})[n] = pend[n]
        for k in ("#held", "#tries"):
            state.get(k, {}).pop(n, None)
    if (landed or by_name) and not dry_run:
        save(path, state)
    mine = pending({"#chunks": pend}, slugs)
    return [n for n in landed if n in mine], [n for n in missing if n in mine]


def due(path, missing, now, backlog=False, max_entries=0):
    """The missing chunks to send again now, whole entries up to max_entries (0: all). `tried` spaces the attempts of
    a chunk that keeps failing, so it comes back later and later and never blocks the others."""
    state = load(path)
    held, tries, out, entries = state.get("#held", {}), state.get("#tries", {}), [], set()
    for n in missing:
        if tries.get(n, (0, 0))[1] > now or (not backlog and held.get(n) == state["#chunks"].get(n)):
            continue
        entries.add(n.split("#", 1)[0])
        if max_entries and len(entries) > max_entries:
            break
        out.append(n)
    return out


def _main(argv):
    cmd, a = argv[0], argv[1:]
    try:
        if cmd == "check":
            load(a[0])
        elif cmd == "plan":
            for slug, sha in plan(load(a[0]), a[1], a[2], a[3] == "1"):
                print("%s\t%s" % (slug, sha))
        elif cmd == "chunkstate":
            print(json.dumps(load(a[0]).get("#chunks", {})))
        elif cmd == "record":
            name = json.loads(sys.stdin.read())["params"]["arguments"]["name"]
            sha = read_manifest(a[1]).get(name)
            if sha:
                record_chunk(a[0], name, sha)
        elif cmd == "tried":
            tried(a[0], json.loads(sys.stdin.read())["params"]["arguments"]["name"], time.time())
        elif cmd == "forget":
            for n in forget(a[0], a[2].split(), read_manifest(a[1])):
                print("forget: %s is in no current plan" % n)
        elif cmd == "commit":
            commit(a[0], open(a[1]).readlines() if os.path.exists(a[1]) else [], open(a[2]).readlines() if os.path.exists(a[2]) else [])
        elif cmd == "mark-synced":
            planned = read_manifest(a[1])
            want = [n for n in a[2].split(",") if n]
            gone = [n for n in want if n not in planned]
            if gone:
                print("mark-synced: not in the current plan, nothing written: " + ", ".join(gone), file=sys.stderr)
                return 3
            state = load(a[0])
            chunks = chunk_map(state)
            for n in want:
                print("mark-synced\t%s\t%s -> %s" % (n, chunks.get(n, "-")[:12], planned[n][:12]), file=sys.stderr)
                chunks[n] = planned[n]
            save(a[0], state)
            print("mark-synced: %d chunk hash(es) written to the ledger, nothing sent" % len(want), file=sys.stderr)
        elif cmd == "reconcile":
            dry = "--dry-run" in a
            slugs = [x for x in a[1:] if not x.startswith("--")]
            landed, missing = reconcile(a[0], slugs, dry)
            for n in landed:
                print("landed\t%s" % n)
            for n in missing:
                print("missing\t%s" % n)
            if "--resend" in a and not dry:
                cap = next((int(x[6:]) for x in a if x.startswith("--max=")), 0)
                for n in missing if slugs else due(a[0], missing, time.time(), "--backlog" in a, cap):
                    print("resend\t%s" % n)
            print("reconcile: %d landed%s, %d missing" % (len(landed), " (not written, dry run)" if dry and landed else "", len(missing)), file=sys.stderr)
        else:
            print("unknown command " + cmd, file=sys.stderr)
            return 2
    except LedgerError as e:
        print("ERROR: " + str(e), file=sys.stderr)
        return EXIT_UNREACHABLE if isinstance(e, GraphError) else EXIT_CORRUPT
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
