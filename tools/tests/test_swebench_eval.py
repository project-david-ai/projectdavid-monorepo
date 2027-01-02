"""The SWE-bench comparison's tooling (tools/eval/swebench, spec 016 phase 4): the instance lists,
the records and outcomes, the report's arithmetic and both arms' drivers against scripted inputs.
Nothing here reaches a model, a dataset or Docker."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import _paths  # noqa: F401

EVAL = _paths.ROOT / "tools" / "eval" / "swebench"
sys.path.insert(0, str(EVAL))

import arm_core  # noqa: E402
import arm_openhands  # noqa: E402
import comparison_report as cr  # noqa: E402
import environment_roots as er  # noqa: E402
import instance_lists as il  # noqa: E402
import outcomes as oc  # noqa: E402


class InstanceListTests(unittest.TestCase):
    def setUp(self):
        self.population = il.read_ids(il.POPULATION_FILE)

    def test_the_committed_lists_are_the_recorded_draw(self):
        self.assertEqual(il.check(), [])

    def test_the_population_is_swe_bench_verified(self):
        self.assertEqual(len(self.population), 500)
        groups = il.by_repository(self.population)
        self.assertEqual(len(groups), 12)
        self.assertEqual(len(groups["django/django"]), 231)
        self.assertEqual(len(groups["sympy/sympy"]), 75)

    def test_the_lists_are_disjoint_stratified_subsets_of_their_sizes(self):
        lists = {name: il.read_ids(il.INSTANCES / f"{name}.txt") for name, _ in il.SIZES}
        self.assertEqual(len(lists["development"]), 50)
        self.assertEqual(len(lists["held_out"]), 100)
        self.assertFalse(set(lists["development"]) & set(lists["held_out"]))
        population = set(self.population)
        counts = {name: len(ids) for name, ids in il.by_repository(self.population).items()}
        for name, ids in lists.items():
            self.assertLessEqual(set(ids), population)
            size = len(ids)
            for repo, group in il.by_repository(ids).items():
                quota = size * counts[repo] / len(self.population)
                self.assertLess(abs(len(group) - quota), 1, (name, repo))

    def test_the_allocation_takes_the_largest_remainders_and_breaks_ties_by_name(self):
        self.assertEqual(il.allocation({"a/x": 1, "b/y": 1, "c/z": 1}, 2), {"a/x": 1, "b/y": 1, "c/z": 0})
        self.assertEqual(il.allocation({"a/x": 5, "b/y": 3, "c/z": 2}, 5), {"a/x": 3, "b/y": 1, "c/z": 1})
        with self.assertRaises(il.ListError):
            il.allocation({"a/x": 2}, 3)

    def test_the_draw_depends_only_on_the_seed(self):
        first = il.draw(self.population, "seed one")
        self.assertEqual(first, il.draw(list(reversed(self.population)), "seed one"))
        self.assertNotEqual(first, il.draw(self.population, "seed two"))

    def test_a_changed_list_fails_the_check(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for path in il.INSTANCES.iterdir():
                shutil.copy(path, directory / path.name)
            ids = il.read_ids(directory / "held_out.txt")
            spare = sorted(set(self.population) - set(ids) - set(il.read_ids(directory / "development.txt")))
            (directory / "held_out.txt").write_text("\n".join(ids[:-1] + [spare[0]]) + "\n")
            self.assertIn("held_out.txt does not match a new draw", il.check(directory))

    def test_ids_are_checked(self):
        self.assertEqual(il.repository("scikit-learn__scikit-learn-13142"), "scikit-learn/scikit-learn")
        with self.assertRaises(il.ListError):
            il.repository("not-an-id")
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "ids.txt"
            path.write_text("django__django-1\ndjango__django-1\n")
            with self.assertRaises(il.ListError):
                il.read_ids(path)


class EnvironmentRootTests(unittest.TestCase):
    def test_every_task_has_a_valid_and_unique_environment_name(self):
        ids = il.read_ids(il.POPULATION_FILE)
        names = [er.environment_name(i) for i in ids]
        self.assertEqual(len(set(names)), len(ids))
        self.assertTrue(all(er.NAME.match(n) for n in names))
        self.assertEqual(er.environment_name("pytest-dev__pytest-10051"), "swe-pytest-10051")

    def test_the_image_and_the_environments_document(self):
        self.assertEqual(
            er.image_name("django__django-11099"),
            "swebench/sweb.eval.x86_64.django_1776_django-11099:latest",
        )
        document = er.environments(["swe-django-11099"], Path("/srv/roots"))
        self.assertEqual(document["standard"], er.STANDARD)
        self.assertEqual(
            document["swe-django-11099"],
            {"root": "/srv/roots/swe-django-11099", "workspace_path": "/testbed"},
        )

    def test_sockets_left_in_an_exported_image_are_removed(self):
        import socket

        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "run").mkdir()
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.bind(str(root / "run" / "left.sock"))
            finally:
                server.close()
            (root / "run" / "file").write_text("kept")
            self.assertEqual(er._remove_sockets(root), ["run/left.sock"])
            self.assertTrue((root / "run" / "file").exists())


def record(instance_id="django__django-1", arm="A", run_end="finished", **fields):
    values = dict(wall_seconds=10.0, model_calls=3, input_tokens=1000, cached_input_tokens=200, output_tokens=50)
    values.update(fields)
    return oc.TaskRecord(instance_id=instance_id, arm=arm, run_end=run_end, **values)


class OutcomeTests(unittest.TestCase):
    def test_a_record_is_checked(self):
        for bad in (
            dict(arm="C"),
            dict(run_end="crashed"),
            dict(cached_input_tokens=2000),
            dict(model_calls=-1),
            dict(input_tokens=True),
            dict(condensations={"forgotten": 1}),
            dict(wall_seconds=-1),
        ):
            with self.subTest(bad=bad), self.assertRaises(oc.RecordError):
                record(**bad)

    def test_records_and_predictions_round_trip(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "records.jsonl"
            records = [record("django__django-1"), record("django__django-2", input_tokens=None)]
            oc.write_records(path, records)
            self.assertEqual(oc.read_records(path), {r.instance_id: r for r in records})
            predictions = Path(scratch) / "predictions.jsonl"
            oc.write_predictions(predictions, "arm", {"b__b-1": "diff", "a__a-1": "  \n"})
            lines = [json.loads(line) for line in predictions.read_text().splitlines()]
            self.assertEqual([line["instance_id"] for line in lines], ["a__a-1", "b__b-1"])
            self.assertEqual(lines[0]["model_patch"], "")
            self.assertEqual(lines[1]["model_patch"], "diff\n")
            self.assertEqual(oc.read_predictions(predictions), {"a__a-1": "", "b__b-1": "diff\n"})
            path.write_text(path.read_text() + path.read_text().splitlines()[0] + "\n")
            with self.assertRaises(oc.RecordError):
                oc.read_records(path)

    def test_the_harness_report_is_read_into_grades(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "results.json"
            path.write_text(json.dumps({
                "resolved_ids": ["a__a-1"], "unresolved_ids": ["a__a-2", "a__a-5"],
                "empty_patch_ids": ["a__a-3"], "error_ids": ["a__a-4"],
                "infra_failure_ids": ["a__a-5"], "schema_version": 2,
            }))
            self.assertEqual(oc.read_grading(path), {
                "a__a-1": "resolved", "a__a-2": "unresolved", "a__a-3": "empty_patch",
                "a__a-4": "patch_failed", "a__a-5": "error",
            })
            path.write_text("{}")
            with self.assertRaises(oc.RecordError):
                oc.read_grading(path)

    def test_the_outcome_rule(self):
        cases = [
            (record(run_end="timeout"), "resolved", "diff", "timeout"),
            (record(wall_seconds=3600.5), "resolved", "diff", "timeout"),
            (record(), "resolved", "diff", "resolved"),
            (record(run_end="turn_budget"), "resolved", "diff", "resolved"),
            (record(run_end="turn_budget"), "unresolved", "diff", "turn_budget"),
            (record(run_end="context_exhausted"), None, "", "context_exhausted"),
            (record(run_end="error"), "unresolved", "diff", "error"),
            (record(), "empty_patch", "", "empty_patch"),
            (record(), None, "", "empty_patch"),
            (record(), "patch_failed", "diff", "patch_failed"),
            (record(), "unresolved", "diff", "unresolved"),
            (record(), "error", "diff", "error"),
            (record(), None, "diff", "error"),
            (None, "resolved", "diff", "error"),
        ]
        for task, grade, patch, expected in cases:
            with self.subTest(task=task, grade=grade):
                self.assertEqual(oc.outcome(task, grade, patch), expected)


class StatisticsTests(unittest.TestCase):
    def assertPair(self, actual, expected, places=4):
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=places)

    def test_the_wilson_interval(self):
        self.assertPair(cr.wilson(5, 10), (0.2366, 0.7634))
        self.assertPair(cr.wilson(0, 10), (0.0, 0.2775))
        self.assertPair(cr.wilson(10, 10), (0.7225, 1.0))
        with self.assertRaises(cr.ReportError):
            cr.wilson(3, 0)

    def test_the_exact_mcnemar_test(self):
        self.assertAlmostEqual(cr.mcnemar_exact(1, 7), 9 / 256 * 2)
        self.assertEqual(cr.mcnemar_exact(7, 1), cr.mcnemar_exact(1, 7))
        self.assertEqual(cr.mcnemar_exact(0, 0), 1.0)
        self.assertEqual(cr.mcnemar_exact(4, 4), 1.0)
        self.assertAlmostEqual(cr.mcnemar_exact(0, 6), 2 / 64)

    def test_newcombes_paired_interval(self):
        # Newcombe's method 10 worked by hand for 1, 1, 7 and 12 (phi = 5 / sqrt(3952)).
        self.assertPair(cr.paired_difference(1, 1, 7, 12), (-0.285714, -0.501663, -0.036053), 5)
        difference, low, high = cr.paired_difference(10, 4, 4, 30)
        self.assertEqual(difference, 0.0)
        self.assertAlmostEqual(-low, high)
        self.assertLess(low, 0)
        self.assertEqual(cr.paired_difference(20, 0, 0, 0)[0], 0.0)
        for counts in [(0, 50, 0, 0), (0, 0, 50, 0), (3, 40, 1, 6)]:
            difference, low, high = cr.paired_difference(*counts)
            self.assertTrue(-1.0 <= low <= difference <= high <= 1.0, counts)


class ReportTests(unittest.TestCase):
    def write_arm(self, directory, arm, resolved, tokens=1_000_000):
        directory.mkdir()
        ids = ["django__django-1", "django__django-2", "django__django-3", "sympy__sympy-1"]
        oc.write_records(directory / "records.jsonl", [
            record(i, arm=arm, input_tokens=tokens, cached_input_tokens=tokens // 2, output_tokens=tokens // 10,
                   condensations={"summarised": 1} if arm == "B" else {})
            for i in ids
        ])
        oc.write_predictions(directory / "predictions.jsonl", f"arm-{arm}", {i: "diff" for i in ids})
        (directory / "grading.json").write_text(json.dumps({
            "resolved_ids": resolved,
            "unresolved_ids": [i for i in ids if i not in resolved],
        }))
        return ids

    def test_a_report_of_two_arms(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            ids = self.write_arm(root / "a", "A", ["django__django-1", "django__django-2"])
            self.write_arm(root / "b", "B", ["django__django-1", "django__django-3", "sympy__sympy-1"])
            prices = root / "prices.json"
            prices.write_text(json.dumps({"currency": "USD", "per_million": {"input": 1.0, "cached_input": 0.1, "output": 4.0}}))
            arms = [cr.Arm.read("A", root / "a", ids), cr.Arm.read("B", root / "b", ids)]
            table = cr.Prices.read(prices)
            summary = arms[0].summary(table)
            # Each task: 500,000 uncached, 500,000 cached, 100,000 output tokens.
            self.assertAlmostEqual(summary["mean_cost"], 0.5 + 0.05 + 0.4)
            self.assertAlmostEqual(summary["cost_per_resolved"], 0.95 * 4 / 2)
            paired = cr.comparison(arms[0], arms[1])
            self.assertEqual((paired["both"], paired["only_first"], paired["only_second"], paired["neither"]), (1, 1, 2, 0))
            self.assertAlmostEqual(paired["difference"], 0.25)
            text = cr.render("development", arms, table, {"model": "qwen"})
            self.assertIn("| resolve rate (95% Wilson interval) | 50.0% (", text)
            self.assertIn("| condensations: summarised | 0 | 4 |", text)
            self.assertIn("Difference in resolve rate (arm B less arm A): +25.0%", text)
            self.assertIn("arm B over arm A: 0.67 times", text)

    def test_unknown_tokens_leave_the_cost_unknown(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            ids = self.write_arm(root / "a", "A", [])
            records = oc.read_records(root / "a" / "records.jsonl")
            records[ids[0]].input_tokens = None
            oc.write_records(root / "a" / "records.jsonl", records.values())
            table = cr.Prices("USD", 1.0, 0.1, 4.0)
            summary = cr.Arm.read("A", root / "a", ids).summary(table)
            self.assertIsNone(summary["mean_cost"])
            self.assertEqual(summary["tasks_with_known_cost"], 3)

    def test_the_price_table_is_checked(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "prices.json"
            for bad in ({"per_million": {"input": 1}}, {"currency": "", "per_million": {"input": 1, "cached_input": 1, "output": 1}},
                        {"currency": "USD", "per_million": {"input": -1, "cached_input": 1, "output": 1}}):
                path.write_text(json.dumps(bad))
                with self.subTest(bad=bad), self.assertRaises(cr.ReportError):
                    cr.Prices.read(path)


class OpenHandsArmTests(unittest.TestCase):
    def output(self, instance_id="django__django-1", calls=3, finish=True, error=None):
        history = [{"kind": "MessageEvent", "timestamp": "2026-12-19T10:00:00"}]
        if finish:
            history.append({"kind": "ActionEvent", "tool_name": "finish", "timestamp": "2026-12-19T10:05:30"})
        else:
            history.append({"kind": "ActionEvent", "tool_name": "terminal", "timestamp": "2026-12-19T10:05:30"})
        return {
            "instance_id": instance_id,
            "test_result": {"git_patch": "diff --git a/x b/x\n"},
            "history": history,
            "metrics": {
                "accumulated_token_usage": {"prompt_tokens": 9000, "completion_tokens": 700, "cache_read_tokens": 4000},
                "token_usages": [{}] * calls,
            },
            "error": error,
        }

    def test_an_output_line_becomes_a_patch_and_a_record(self):
        patch, task = arm_openhands.record_from_output(self.output())
        self.assertEqual(patch, "diff --git a/x b/x\n")
        self.assertEqual((task.arm, task.run_end, task.wall_seconds, task.model_calls), ("A", "finished", 330.0, 3))
        self.assertEqual((task.input_tokens, task.cached_input_tokens, task.output_tokens), (9000, 4000, 700))
        self.assertEqual(arm_openhands.record_from_output(self.output(calls=100, finish=False))[1].run_end, "turn_budget")
        self.assertEqual(arm_openhands.record_from_output(self.output(error="Instance timed out after 14400s"))[1].run_end, "timeout")
        self.assertEqual(arm_openhands.record_from_output(self.output(error="RuntimeError: boom"))[1].run_end, "error")

    def test_a_task_without_output_is_an_error_and_the_newest_line_wins(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "output.jsonl"
            first, second = self.output(calls=2), self.output(calls=5)
            path.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n" + json.dumps(self.output("other__other-1")) + "\n")
            patches, records = arm_openhands.convert(path, ["django__django-1", "django__django-2"])
            self.assertEqual(records["django__django-1"].model_calls, 5)
            self.assertEqual((records["django__django-2"].run_end, patches["django__django-2"]), ("error", ""))
            self.assertNotIn("other__other-1", records)

    def test_the_command_holds_the_protocols_budgets_and_the_key_stays_private(self):
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "a"
            argv = arm_openhands.prepare("development", out, "https://core.example/v1", "secret-value", workers=2)
            for flag, value in (("--max-iterations", "100"), ("--n-critic-runs", "1"), ("--critic", "pass"),
                                ("--max-retries", "0"), ("--workspace", "docker")):
                self.assertEqual(argv[argv.index(flag) + 1], value)
            config = out / "llm_config.json"
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
            self.assertEqual(json.loads(config.read_text())["max_output_tokens"], 16384)
            self.assertEqual(len((out / "instances.txt").read_text().split()), 50)
            self.assertNotIn("secret-value", " ".join(argv))


class FakeCore:
    """A scripted deployment: the Run takes ``turns`` turns, ``seconds_per_turn`` apart on the
    fake clock, then ends with ``status`` (and ``reason``), unless it is cancelled first."""

    def __init__(self, turns=3, status="completed", reason=None, seconds_per_turn=1.0):
        self.turns, self.status, self.reason = turns, status, reason
        self.seconds_per_turn = seconds_per_turn
        self.now = 0.0
        self.turn = 0
        self.cancelled = threading.Event()
        self.calls = []

    def clock(self):
        return self.now

    def create_assistant(self, environment):
        self.calls.append(("assistant", environment))
        return "asst"

    def delete_assistant(self, assistant_id):
        self.calls.append(("delete_assistant", assistant_id))

    def create_thread(self):
        return "thread"

    def upload_workspace(self, thread_id, directory):
        self.calls.append(("upload", str(directory)))

    def add_message(self, thread_id, assistant_id, text):
        self.calls.append(("message", text))
        return "message"

    def create_run(self, thread_id, assistant_id):
        return "run"

    def stream(self, thread_id, assistant_id, message_id, run_id):
        while self.turn < self.turns and not self.cancelled.is_set():
            self.turn += 1
            self.now += self.seconds_per_turn
            yield {"type": "content"}
            self.cancelled.wait(0.005)

    def progress(self, run_id):
        if self.cancelled.is_set():
            return {"status": "cancelled", "turn": self.turn, "failure": {"reason_code": "cancelled"}}
        if self.turn >= self.turns:
            failure = {"reason_code": self.reason} if self.reason else None
            return {"status": self.status, "turn": self.turn, "failure": failure}
        return {"status": "in_progress", "turn": self.turn}

    def cancel(self, run_id):
        self.calls.append(("cancel", run_id))
        self.cancelled.set()

    def workspace_diff(self, thread_id):
        return "diff --git a/x b/x\n"

    def delete_workspace(self, thread_id):
        self.calls.append(("delete_workspace", thread_id))

    def usage(self, run_id):
        return {"attempts": self.turn + 1, "input_tokens": 5000, "cached_input_tokens": 1000, "output_tokens": 300}

    def event_types(self, run_id):
        return ["session_started", "context_masked", "context_summarised", "context_masked"]


class CoreArmTests(unittest.TestCase):
    task = arm_core.Task("django__django-11099", "The issue text.", "abc123")
    limits = arm_core.Limits(poll_seconds=0.01, grace_seconds=5)

    def run_task(self, core, limits=None):
        return arm_core.run_task(
            core, self.task, Path("/tmp/testbed"), limits or self.limits,
            clock=core.clock, normalise=lambda testbed, diff, base: f"normalised {base}\n",
        )

    def test_a_task_that_finishes(self):
        core = FakeCore(turns=3)
        patch, task = self.run_task(core)
        self.assertEqual(patch, "normalised abc123\n")
        self.assertEqual((task.arm, task.run_end, task.model_calls), ("B", "finished", 4))
        self.assertEqual(task.condensations, {"masked": 2, "summarised": 1, "truncated": 0})
        self.assertIn(("assistant", "swe-django-11099"), core.calls)
        self.assertIn(("message", "The issue text."), core.calls)
        self.assertNotIn(("cancel", "run"), core.calls)
        self.assertEqual(core.calls[-2:], [("delete_workspace", "thread"), ("delete_assistant", "asst")])

    def test_the_turn_budget_and_the_wall_time_stop_the_run(self):
        core = FakeCore(turns=1000)
        _, task = self.run_task(core, arm_core.Limits(turn_budget=5, poll_seconds=0.01, grace_seconds=5))
        self.assertEqual(task.run_end, "turn_budget")
        self.assertIn(("cancel", "run"), core.calls)
        self.assertLess(core.turn, 1000)
        core = FakeCore(turns=1000, seconds_per_turn=600)
        _, task = self.run_task(core)
        self.assertEqual(task.run_end, "timeout")

    def test_how_a_run_ended_is_read_from_its_progress(self):
        self.assertEqual(self.run_task(FakeCore(status="failed", reason="context_exhausted"))[1].run_end, "context_exhausted")
        self.assertEqual(self.run_task(FakeCore(status="failed", reason="max_turns"))[1].run_end, "turn_budget")
        self.assertEqual(self.run_task(FakeCore(status="failed", reason="run_failed"))[1].run_end, "error")

    def test_the_prediction_is_the_workspace_diff_read_back_with_git(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as scratch:
            testbed = Path(scratch) / "testbed"
            testbed.mkdir()
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

            def git(*args, cwd=testbed):
                return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout

            git("init", "-q")
            (testbed / ".gitignore").write_text("__pycache__/\n")
            (testbed / "x.py").write_text("a = 1\n")
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            base = git("rev-parse", "HEAD").strip()
            after = Path(scratch) / "after"
            shutil.copytree(testbed, after, ignore=shutil.ignore_patterns(".git"))
            (after / "x.py").write_text("a = 2\n")
            (after / "__pycache__").mkdir()
            (after / "__pycache__" / "x.cpython-311.pyc").write_text("cache")
            before = Path(scratch) / "before"
            shutil.copytree(testbed, before, ignore=shutil.ignore_patterns(".git"))
            diff = subprocess.run(["git", "diff", "--no-index", "--binary", "before", "after"], cwd=scratch,
                                  capture_output=True, text=True).stdout
            diff = diff.replace("a/before/", "a/").replace("b/after/", "b/").replace(" before/", " ").replace(" after/", " ")
            patch = arm_core.patch_from_workspace_diff(testbed, diff, base)
            self.assertIn("-a = 1\n+a = 2\n", patch)
            self.assertNotIn("__pycache__", patch)
            self.assertEqual((testbed / "x.py").read_text(), "a = 1\n")


if __name__ == "__main__":
    unittest.main()
