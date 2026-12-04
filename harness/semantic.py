"""Local code embeddings and a content-addressed, incrementally refreshed index.

Python source is parsed, never imported or executed. Only Project's allowed
snapshots enter the index. Model downloads are an explicit setup operation.
"""

import ast
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import tempfile
import time

from .errors import ThorError
from .project import Project

LOCAL = Path(__file__).resolve().parent.parent / ".local"
MODEL = "BAAI/bge-small-en-v1.5"
MODEL_CACHE = LOCAL / "models" / "fastembed"
FORMAT = 1
BLOCK_LINES = 60
MAX_BLOCKS = 5000


def code_blocks(files: dict[str, bytes]) -> list[dict]:
    """Extract functions/methods and remaining short module/class blocks."""
    blocks = []
    for path, data in sorted(files.items()):
        source = data.decode("utf-8")
        lines = source.splitlines(keepends=True)
        try:
            tree = ast.parse(source, filename=path)
        except (SyntaxError, ValueError, RecursionError):
            raise ThorError(f"Cannot index invalid Python source: {path}.") from None
        sha = hashlib.sha256(data).hexdigest()
        occurrences = {}

        def add(symbol, start, end):
            occurrences[symbol] = occurrences.get(symbol, 0) + 1
            if occurrences[symbol] > 1:
                symbol += f"@{occurrences[symbol]}"
            for part, first in enumerate(range(start, end + 1, BLOCK_LINES), 1):
                last = min(first + BLOCK_LINES - 1, end)
                name = symbol if end - start < BLOCK_LINES else f"{symbol}#{part}"
                content = "".join(lines[first - 1:last])
                text = f"{path}\n{name}\n{content}"
                blocks.append({"id": f"{path}::{name}", "path": path, "symbol": name,
                               "start_line": first, "end_line": last, "sha256": sha,
                               "text": text, "content_sha256": hashlib.sha256(text.encode()).hexdigest()})

        def scope(nodes, prefix=""):
            other = []
            group = 0

            def flush():
                nonlocal group
                if other:
                    group += 1
                    add(prefix + f"<block>{group}", other[0].lineno, other[-1].end_lineno)
                    other.clear()

            for node in nodes:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    flush()
                    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                    add(prefix + node.name, start, node.end_lineno)
                elif isinstance(node, ast.ClassDef):
                    flush()
                    # Class declaration/decorators remain searchable too.
                    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                    first = node.body[0]
                    body_start = min([first.lineno, *(d.lineno for d in getattr(first, "decorator_list", ()))])
                    add(prefix + node.name + ".<header>", start, body_start - 1)
                    scope(node.body, prefix + node.name + ".")
                else:
                    other.append(node)
            flush()

        scope(tree.body)
        if len(blocks) > MAX_BLOCKS:
            raise ThorError("Code index exceeds 5000 blocks.")
    return blocks


def normalized(vector) -> list[float]:
    try:
        values = [float(value) for value in vector]
        norm = math.sqrt(sum(value * value for value in values))
        if not values or len(values) > 8192 or not math.isfinite(norm) or norm == 0:
            raise ValueError
        return [value / norm for value in values]
    except (ValueError, TypeError, OverflowError):
        raise ThorError("Embedding backend returned an invalid vector.") from None


class FastEmbedder:
    """CPU inference only; normal searches cannot fetch missing model files."""

    def __init__(self, download=False):
        try:
            from fastembed import TextEmbedding
        except ImportError:
            raise ThorError("Local search requires: python -m pip install -r requirements-semantic.txt (use the project virtual environment).") from None
        try:
            self.model = TextEmbedding(model_name=MODEL, cache_dir=str(MODEL_CACHE), threads=2,
                                       providers=["CPUExecutionProvider"], local_files_only=not download)
            # Include actual model/tokenizer bytes and library version in the
            # cache identity so replacing weights cannot reuse old vectors.
            digest = hashlib.sha256()
            for file in sorted(MODEL_CACHE.rglob("*")):
                if file.is_file() and file.suffix in (".onnx", ".json", ".txt"):
                    if not file.resolve().is_relative_to(MODEL_CACHE.resolve()):
                        raise ValueError("Model artifact leaves its local cache")
                    digest.update(str(file.relative_to(MODEL_CACHE)).encode())
                    with file.open("rb") as stream:
                        while chunk := stream.read(1024 * 1024):
                            digest.update(chunk)
            self.identity = f"fastembed:{importlib.metadata.version('fastembed')}:{MODEL}:{digest.hexdigest()}"
        except Exception:
            raise ThorError("Local embedding model could not load. Run python -m harness index --workspace demo --download-model once, then retry in the same virtual environment.") from None

    def documents(self, texts):
        return [normalized(vector) for vector in self.model.passage_embed(texts, batch_size=16)]

    def query(self, text):
        return normalized(next(iter(self.model.query_embed(text))))


def public_block(block):
    return {key: block[key] for key in ("id", "path", "symbol", "start_line", "end_line", "sha256")}


class SemanticIndex:
    def __init__(self, project: Project, embedder, cache: Path | None = None):
        self.project, self.embedder = project, embedder
        workspace_id = hashlib.sha256(str(project.root).encode()).hexdigest()[:24]
        self.cache = cache or LOCAL / "indexes" / workspace_id / "index.json"
        if self.cache.resolve().is_relative_to(project.root):
            raise ThorError("Index cache must be outside the searchable demo workspace.")
        self.blocks = []
        self.files = None
        self.stats = None

    def _load(self):
        try:
            if self.cache.is_symlink() or self.cache.is_junction() or self.cache.stat().st_size > 100 * 1024 * 1024:
                return {}, {}
            data = json.loads(self.cache.read_text(encoding="utf-8"))
            if data["format"] != FORMAT or data["model"] != self.embedder.identity:
                return {}, {}
            # Paths, source, line ranges and block identities are never trusted
            # from disk: refresh re-extracts them from the current snapshot.
            files = data["files"]
            if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
                return {}, {}
            return files, {item["content_sha256"]: normalized(item["vector"]) for item in data["vectors"]}
        except (OSError, ValueError, TypeError, KeyError, ThorError):
            return {}, {}

    def refresh(self) -> dict:
        started = time.perf_counter()
        files = self.project.snapshot()
        hashes = Project.hashes(files)
        if hashes == self.files:
            return {**self.stats, "embedded": 0, "reused": len(self.blocks), "changed": False,
                    "added": [], "edited": [], "deleted": [],
                    "seconds": time.perf_counter() - started}
        blocks = code_blocks(files)
        if self.files is None:
            previous, old = self._load()
        else:
            previous = self.files
            old = {b["content_sha256"]: b["vector"] for b in self.blocks}
        missing = [b for b in blocks if b["content_sha256"] not in old]
        if missing:
            try:
                vectors = self.embedder.documents([b["text"] for b in missing])
            except Exception as error:
                raise ThorError("Local document embedding failed; index was not updated.") from error
            if len(vectors) != len(missing):
                raise ThorError("Embedding count did not match code blocks; index was not updated.")
            for block, vector in zip(missing, vectors):
                old[block["content_sha256"]] = normalized(vector)
        for block in blocks:
            block["vector"] = old[block["content_sha256"]]
        if len({len(b["vector"]) for b in blocks}) > 1:
            raise ThorError("Embedding dimensions differ; remove the local index cache and retry.")
        if Project.hashes(self.project.snapshot()) != hashes:
            raise ThorError("Project changed during indexing; retry the search.")
        payload = {"format": FORMAT, "model": self.embedder.identity, "files": hashes,
                   "vectors": [{"content_sha256": b["content_sha256"], "vector": b["vector"]} for b in blocks],
                   "blocks": [public_block(b) for b in blocks]}
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache.parent,
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, allow_nan=False)
            os.replace(temporary, self.cache)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.stats = {"files": len(files), "blocks": len(blocks), "embedded": len(missing),
                      "reused": len(blocks) - len(missing), "changed": hashes != previous,
                      "added": sorted(set(hashes) - set(previous)),
                      "edited": sorted(k for k in hashes.keys() & previous.keys() if hashes[k] != previous[k]),
                      "deleted": sorted(set(previous) - set(hashes)), "cache": str(self.cache),
                      "seconds": time.perf_counter() - started}
        self.files, self.blocks = hashes, blocks
        return self.stats

    def lookup(self, query: str, top_k: int = 3) -> dict:
        """Search already-indexed vectors. Caller must refresh first."""
        if not isinstance(query, str) or not query.strip() or len(query.encode()) > 2048 or "\x00" in query:
            raise ThorError("Semantic query must be nonempty and at most 2048 UTF-8 bytes.")
        if type(top_k) is not int or not 1 <= top_k <= 10:
            raise ThorError("top_k must be an integer from 1 to 10.")
        if self.files is None:
            raise ThorError("Refresh the code index before searching.")
        try:
            vector = normalized(self.embedder.query(query))
        except Exception as error:
            raise ThorError("Local query embedding failed.") from error
        hits = []
        for block in self.blocks:
            if len(vector) != len(block["vector"]):
                raise ThorError("Query and index embedding dimensions differ; rebuild the index.")
            hits.append({**public_block(block), "score": sum(a * b for a, b in zip(vector, block["vector"]))})
        hits.sort(key=lambda hit: (-hit["score"], hit["path"], hit["start_line"], hit["id"]))
        return {"ok": True, "query": query, "backend": "local-embedding", "model": MODEL,
                "hits": hits[:top_k], "truncated": len(hits) > top_k}

    def search(self, query: str, top_k: int = 3) -> dict:
        stats = self.refresh()
        result = self.lookup(query, top_k)
        if Project.hashes(self.project.snapshot()) != self.files:
            raise ThorError("Project changed during search; retry for current line ranges.")
        return {**result, "index": stats}
