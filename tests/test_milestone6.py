"""Index lifecycle, scope, tool protocol and benchmark accounting without downloads.

FakeEmbedder is a deterministic test double, never reported as a real model.
The optional real-model smoke/benchmark is run separately via the CLI.
"""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness.agent import ToolAgent
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.project import Project
from harness.search_comparison import compare_search, distinct_text_blocks
from harness.semantic import SemanticIndex, code_blocks
from harness.tools import ToolDispatcher
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response


class FakeEmbedder:
    identity = "test-double-v1"

    def __init__(self):
        self.calls = []

    def documents(self, texts):
        self.calls.append(list(texts))
        return [self.query(text) for text in texts]

    def query(self, text):
        text = text.lower()
        return [1 + text.count(word) for word in ("product", "difference", "sum", "operands")]


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.demo = self.root / "demo"
        self.demo.mkdir()
        self.workspace = Workspace(str(self.demo))
        self.workspace.path.write_text('def add(a, b):\n    """sum"""\n    return a + b\n', encoding="utf-8")
        self.project = Project(self.workspace, ("configured-credential",))
        self.backend = FakeEmbedder()
        self.cache = self.root / "cache" / "index.json"
        self.index = SemanticIndex(self.project, self.backend, self.cache)

    def test_extracts_decorated_methods_async_and_long_blocks_without_importing(self):
        source = b'raise RuntimeError("must never execute")\nclass A:\n    @decorator\n    async def value(self):\n        return 1\n'
        blocks = code_blocks({"app.py": source})
        method = next(b for b in blocks if b["symbol"] == "A.value")
        self.assertEqual((method["start_line"], method["end_line"]), (3, 5))
        self.assertEqual(next(b for b in blocks if b["symbol"] == "A.<header>")["end_line"], 2)
        long = code_blocks({"app.py": ("def long():\n" + "    pass\n" * 70).encode()})
        self.assertEqual([(b["start_line"], b["end_line"]) for b in long], [(1, 60), (61, 71)])

    def test_duplicate_definitions_have_distinct_ids(self):
        blocks = code_blocks({"app.py": b'def same():\n pass\ndef same():\n pass\n'})
        self.assertEqual(len({b["id"] for b in blocks}), 2)

    def test_index_never_includes_secrets_dependencies_or_generated_files(self):
        for name, data in {"secrets.py": "x=1", "private.py": "x='configured-credential'",
                           "generated_output.py": "x=1", ".hidden.py": "x=1"}.items():
            (self.demo / name).write_text(data, encoding="utf-8")
        for name in (".git", "dependencies", "output"):
            (self.demo / name).mkdir()
            (self.demo / name / "other.py").write_text("x=1", encoding="utf-8")
        self.index.refresh()
        self.assertEqual(set(self.index.files), {"app.py"})
        self.assertNotIn("configured-credential", self.cache.read_text())

    def test_incremental_edit_add_delete_and_cache_reload(self):
        self.assertEqual(self.index.refresh()["embedded"], 1)
        self.assertEqual(self.index.refresh()["embedded"], 0)
        self.workspace.path.write_text(self.workspace.path.read_text() + '\ndef product(a,b):\n return a*b\n')
        result = self.index.refresh()
        self.assertEqual((result["embedded"], result["reused"]), (1, 1))
        self.assertEqual(result["edited"], ["app.py"])
        other = self.demo / "other.py"
        other.write_text('def minus(a,b):\n return a-b\n')
        self.assertEqual(self.index.refresh()["added"], ["other.py"])
        other.unlink()
        self.assertEqual(self.index.refresh()["deleted"], ["other.py"])
        self.assertFalse(any(b["path"] == "other.py" for b in self.index.search("minus")["hits"]))
        backend = FakeEmbedder()
        loaded = SemanticIndex(self.project, backend, self.cache)
        self.assertEqual(loaded.refresh()["embedded"], 0)
        self.assertEqual(backend.calls, [])
        self.workspace.path.write_text('def replacement():\n return 42\n')
        self.assertEqual(loaded.refresh()["embedded"], 1)
        self.assertEqual([b["symbol"] for b in loaded.blocks], ["replacement"])

    def test_line_shift_refresh_reuses_vectors_and_returns_current_ranges(self):
        before = self.index.search("sum")["hits"][0]
        self.workspace.path.write_bytes(b"# shifted\n" + self.workspace.read())
        after = self.index.search("sum")
        self.assertEqual(after["index"]["embedded"], 0)
        self.assertEqual(after["hits"][0]["start_line"], before["start_line"] + 1)
        self.assertEqual(after["hits"][0]["end_line"], before["end_line"] + 1)
        self.assertNotEqual(after["hits"][0]["sha256"], before["sha256"])

    def test_model_change_rebuilds_vectors(self):
        self.index.refresh()
        backend = FakeEmbedder()
        backend.identity = "different-model"
        self.assertEqual(SemanticIndex(self.project, backend, self.cache).refresh()["embedded"], 1)

    def test_corrupt_cache_rebuilds_but_invalid_source_cannot_return_stale_results(self):
        self.cache.parent.mkdir()
        self.cache.write_text('{invalid')
        self.assertEqual(self.index.refresh()["embedded"], 1)
        self.workspace.path.write_text('def broken(\n')
        with self.assertRaisesRegex(ThorError, "invalid Python"):
            self.index.search("sum")

    def test_source_change_during_embedding_rejects_result(self):
        original = self.backend.documents

        def mutate(texts):
            self.workspace.path.write_text('x = 2\n')
            return original(texts)

        self.backend.documents = mutate
        with self.assertRaisesRegex(ThorError, "changed during indexing"):
            self.index.refresh()
        self.assertFalse(self.cache.exists())

    def test_bad_vectors_and_query_bounds_fail(self):
        self.backend.documents = lambda texts: [[float('nan')]]
        with self.assertRaises(ThorError):
            self.index.refresh()
        self.backend = FakeEmbedder()
        index = SemanticIndex(self.project, self.backend, self.cache)
        index.refresh()
        for query, top_k in (("", 3), ("x" * 2049, 3), ("sum", 0), ("sum", True), ("sum", 11)):
            with self.subTest(query=query[:10], top_k=top_k), self.assertRaises(ThorError):
                index.lookup(query, top_k)

    def test_tool_returns_ranges_then_read_lines_and_refreshes(self):
        tools = ToolDispatcher(self.workspace, lambda patch: True, semantic_index=self.index)
        result = tools.execute("semantic_search", '{"query":"sum"}')
        self.assertTrue(result["ok"], result)
        hit = result["hits"][0]
        read = tools.execute("read_lines", json.dumps({"path": hit["path"], "start_line": hit["start_line"], "end_line": hit["end_line"]}))
        self.assertTrue(read["ok"])
        self.assertEqual(read["sha256"], hit["sha256"])
        self.workspace.path.write_bytes(b"# shift\n" + self.workspace.read())
        self.assertEqual(tools.execute("semantic_search", '{"query":"sum"}')["hits"][0]["start_line"], 2)
        self.assertFalse(tools.execute("semantic_search", '{"query":"sum","top_k":11}')["ok"])

    def test_tool_is_opt_in_and_agent_traces_semantic_hit(self):
        client = OpenRouterClient("test-fixture-key", "test/model")
        tracer = TraceRecorder()
        with patch("harness.semantic.FastEmbedder", return_value=self.backend), patch("harness.semantic.LOCAL", self.root / "local"), patch("harness.openrouter.urlopen") as send:
            send.side_effect = [response(calls=[call("semantic_search", {"query": "sum"}, "s1")]), response(content="Found the code")]
            agent = ToolAgent(self.workspace, client, lambda patch: True, tracer, 2, require_search=True, semantic_search=True)
            result = agent.run("Find arithmetic")
        self.assertEqual(result.stop_reason, "model finished")
        self.assertIn("semantic_search", [t["function"]["name"] for t in agent.tool_schemas])
        self.assertTrue(any(s.name == "search.hit" for s in tracer.spans))
        hit_span = next(s for s in tracer.spans if s.name == "search.hit")
        self.assertEqual(hit_span.attributes["thor.search.path"], "app.py")
        self.assertEqual(hit_span.attributes["thor.search.end_line"], 3)
        second_payload = json.loads(send.call_args_list[1].args[0].data)
        self.assertEqual(second_payload["messages"][-1]["tool_call_id"], "s1")
        later_model = [s for s in tracer.spans if s.name == "openrouter.chat"][1]
        self.assertEqual(later_model.attributes["thor.received_positive_search_call_ids"], ["s1"])
        disabled = ToolAgent(self.workspace, Mock(), lambda patch: True, TraceRecorder())
        self.assertNotIn("semantic_search", [t["function"]["name"] for t in disabled.tool_schemas])

    def test_missing_model_stops_before_inference(self):
        client = Mock()
        with patch("harness.semantic.FastEmbedder", side_effect=ThorError("model not installed")):
            with self.assertRaisesRegex(ThorError, "not installed"):
                ToolAgent(self.workspace, client, lambda patch: True, TraceRecorder(), semantic_search=True)
        client.tool_chat.assert_not_called()

    def test_text_hits_are_deduplicated_by_block_not_line(self):
        blocks = code_blocks({"app.py": b'def first():\n x=1\n return x\ndef second():\n return 2\n'})
        raw = {"hits": [{"path":"app.py", "line_number": line, "line":"match"} for line in (1,2,3,4,5)]}
        self.assertEqual([b["symbol"] for b in distinct_text_blocks(raw, blocks)], ["first", "second"])

    def test_four_question_report_marks_answers_and_preserves_demo(self):
        source = Path(__file__).resolve().parent.parent / "demo"
        for path in source.glob("*.py"):
            shutil.copyfile(path, self.demo / path.name)
        before = self.project.snapshot()
        report = compare_search(self.project, self.backend, self.root / "experiment")
        self.assertEqual(len(report["rows"]), 4)
        self.assertEqual(report["summary"]["text"]["hits_out_of_four"], 4)
        self.assertTrue(report["refresh_check"]["current_lines_verified"])
        self.assertEqual(before, self.project.snapshot())
        manifest = json.loads((self.root / "experiment" / "marked-answers.json").read_text())
        self.assertEqual(len(manifest["questions"]), 4)
        for row in report["rows"]:
            for method in ("text", "semantic"):
                self.assertLessEqual(len({h["id"] for h in row[method]["hits"]}), 3)
                self.assertGreaterEqual(row[method]["seconds"], 0)
