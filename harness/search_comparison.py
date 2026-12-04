"""Reproducible four-question literal/embedding lookup comparison, without APIs."""

import hashlib
import json
from pathlib import Path
import tempfile
import time

from .errors import ThorError
from .project import Project, check_ripgrep
from .semantic import SemanticIndex, code_blocks, public_block
from .workspace import Workspace

DEFAULT_QUESTIONS = Path(__file__).resolve().parent.parent / "docs" / "search-questions.json"


def distinct_text_blocks(result, blocks):
    """Map literal line hits to the same blocks used by semantic search."""
    hits, seen = [], set()
    for hit in result["hits"]:
        matches = [b for b in blocks if b["path"] == hit["path"]
                   and b["start_line"] <= hit["line_number"] <= b["end_line"]]
        if not matches:
            continue
        block = min(matches, key=lambda b: (b["end_line"] - b["start_line"], b["id"]))
        if block["id"] not in seen:
            seen.add(block["id"])
            hits.append({**public_block(block), "matching_line": hit["line_number"], "line": hit["line"]})
        if len(hits) == 3:
            break
    return hits


def compare_search(project, embedder, output: Path, questions_path=DEFAULT_QUESTIONS):
    output = output.resolve()
    if output.is_relative_to(project.root):
        raise ThorError("Comparison output must be outside the demo workspace.")
    if output.exists():
        raise ThorError("Choose a new comparison output directory; previous evidence is preserved.")
    check_ripgrep()
    raw = questions_path.read_bytes()
    try:
        questions = json.loads(raw)
        if (not isinstance(questions, list) or len(questions) != 4
                or [q["kind"] for q in questions].count("exact-name") != 2
                or [q["kind"] for q in questions].count("plain-English") != 2
                or any(not isinstance(q[key], str) or not q[key].strip()
                       for q in questions for key in ("question", "answer", "grep_query", "embedding_query"))):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ThorError("Question file must contain four marked questions, two exact-name and two plain-English, with both queries.") from None
    baseline = project.snapshot()
    blocks = code_blocks(baseline)
    by_id = {b["id"]: b for b in blocks}
    for question in questions:
        if question["answer"] not in by_id:
            raise ThorError(f"Marked answer is absent: {question['answer']}.")
        question["marked_answer"] = public_block(by_id[question["answer"]])
    # Persist questions/answers and source hashes BEFORE either search runs.
    output.mkdir(parents=True)
    manifest = {"questions_sha256": hashlib.sha256(raw).hexdigest(), "questions": questions,
                "source_sha256": Project.hashes(baseline), "model_identity": embedder.identity}
    (output / "marked-answers.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    index = SemanticIndex(project, embedder, output / "index.json")
    indexing = index.refresh()
    embedder.query("local code lookup")  # Warm model inference; no result ranking.
    rows = []
    for question in questions:
        started = time.perf_counter()
        text = project.search(question["grep_query"])
        text_hits = distinct_text_blocks(text, index.blocks)
        text_seconds = time.perf_counter() - started
        if text["truncated"]:
            raise ThorError("Text results exceed 100 lines; choose a narrower predeclared query and rerun in a fresh output folder.")
        started = time.perf_counter()
        semantic = index.lookup(question["embedding_query"], 3)
        semantic_seconds = time.perf_counter() - started
        rows.append({**question,
                     "text": {"query": question["grep_query"], "hits": text_hits,
                              "answer_found": any(b["id"] == question["answer"] for b in text_hits),
                              "seconds": text_seconds},
                     "semantic": {"query": question["embedding_query"], "hits": semantic["hits"],
                                  "answer_found": any(b["id"] == question["answer"] for b in semantic["hits"]),
                                  "seconds": semantic_seconds}})
    if Project.hashes(project.snapshot()) != manifest["source_sha256"]:
        raise ThorError("Project changed during comparison; results are invalid.")
    # Edit a disposable copy, shift every source line by one, refresh the same
    # cached index and repeat the first query. Main demo and tests stay intact.
    question = questions[0]
    path = question["marked_answer"]["path"]
    with tempfile.TemporaryDirectory(prefix="thor-index-refresh-") as folder:
        root = Path(folder)
        for name, data in baseline.items():
            (root / name).write_bytes(data)
        copied = SemanticIndex(Project(Workspace(folder)), embedder, output / "refresh-index.json")
        copied.refresh()
        before = copied.lookup(question["embedding_query"], 3)
        before_block = next(b for b in copied.blocks if b["id"] == question["answer"])
        (root / path).write_bytes(b"# Step 6 index refresh check.\n" + baseline[path])
        stats = copied.refresh()
        after = copied.lookup(question["embedding_query"], 3)
        after_block = next(b for b in copied.blocks if b["id"] == question["answer"])
        current = any(b["id"] == question["answer"] and b["start_line"] == before_block["start_line"] + 1
                      and b["end_line"] == before_block["end_line"] + 1 for b in after["hits"])
        refresh = {"workspace": "disposable copy", "edit": f"prepend one comment line to {path}",
                   "query": question["embedding_query"], "index": stats, "before": before["hits"],
                   "after": after["hits"], "before_answer": public_block(before_block),
                   "after_answer": public_block(after_block), "current_lines_verified": current,
                   "source_sha256": copied.files}
    report = {**manifest, "indexing": indexing, "rows": rows, "refresh_check": refresh,
              "timing_policy": "Single warm lookup per question, after indexing/model warmup. Text includes safe staging, ripgrep and block mapping; semantic includes query embedding and cosine ranking. Excludes setup, model load, indexing and freshness scans. No statistical speed claim.",
              "ranking_policy": "First three distinct AST functions/short blocks. Text order: path then line; semantic: descending cosine, then path/line. No relevance threshold. Both methods include visible tests.",
              "summary": {method: {"hits_out_of_four": sum(row[method]["answer_found"] for row in rows),
                                    "lookup_seconds": sum(row[method]["seconds"] for row in rows)}
                          for method in ("text", "semantic")}}
    if Project.hashes(project.snapshot()) != manifest["source_sha256"]:
        raise ThorError("Main project changed during refresh verification.")
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def print_search_comparison(report):
    for row in report["rows"]:
        answer = row["marked_answer"]
        print(f"\nQuestion ({row['kind']}): {row['question']}")
        print(f"Marked before search: {answer['id']} ({answer['start_line']}-{answer['end_line']})")
        for method in ("text", "semantic"):
            result = row[method]
            print(f"{method}: {result['query']!r}; hit={result['answer_found']}; {result['seconds'] * 1000:.2f} ms")
            for hit in result["hits"]:
                score = f"; cosine={hit['score']:.4f}" if "score" in hit else ""
                print(f"  {hit['path']}:{hit['start_line']}-{hit['end_line']} {hit['symbol']}{score}")
                if "line" in hit:
                    print(f"    {hit['matching_line']}: {hit['line']}")
    for method, result in report["summary"].items():
        print(f"{method}: {result['hits_out_of_four']}/4; total lookup time after indexing: {result['lookup_seconds'] * 1000:.2f} ms")
    refresh = report["refresh_check"]
    print(f"Refresh: {refresh['edit']}; current lines verified={refresh['current_lines_verified']}")
    print(f"Repeated semantic query: {refresh['query']!r}")
    for label in ("before", "after"):
        for hit in refresh[label]:
            print(f"  {label}: {hit['path']}:{hit['start_line']}-{hit['end_line']} {hit['symbol']}")
    print(report["timing_policy"])
