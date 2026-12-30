"""Unit tests for the pure helpers in tools/perf/stage_profile.py and gen_polyglot.py.

Measuring needs git, bazel and a bazel-diff binary; parsing the shim's log, the interval math and
the rendering do not.

Run via Bazel:
    bazel test //tools/perf:stage_profile_test
"""

import unittest

import gen_polyglot as gp
import stage_profile as sp


class DescribeTest(unittest.TestCase):
    def test_names_the_bazel_command(self):
        self.assertEqual(sp.describe("info release output_base"), "info")
        self.assertEqual(sp.describe("--bazelrc=/dev/null mod graph --output=json"), "mod graph")
        self.assertEqual(sp.describe("mod show_repo @@a @@b"), "mod show_repo")
        self.assertEqual(sp.describe("query --output streamed_proto"), "query")
        self.assertEqual(sp.describe("--version"), "?")


class SummarizeTest(unittest.TestCase):
    def test_parses_the_log(self):
        text = "1.5\t2.0\tinfo release\n2.0\t3.0\tmod dump_repo_mapping  a+\n"
        self.assertEqual(sp.parse_log(text), [("info", 1.5, 2.0), ("mod dump_repo_mapping", 2.0, 3.0)])

    def test_overlapping_calls_count_once(self):
        calls = [("a", 0.0, 2.0), ("b", 1.0, 3.0), ("c", 1.5, 2.5), ("d", 5.0, 6.0)]
        self.assertEqual(sp.covered_seconds(calls), 4.0)
        self.assertEqual(sp.covered_seconds([]), 0.0)

    def test_repeated_calls_add_up_and_the_rest_is_bazel_diff(self):
        row = sp.summarize(5.0, [("mod graph", 0.0, 1.0), ("query", 1.0, 3.0), ("query", 3.0, 4.0)])
        self.assertEqual(
            row, {"wall": 5.0, "bazel mod graph": 1.0, "bazel query": 3.0, "bazel-diff itself": 1.0}
        )


class RenderTest(unittest.TestCase):
    def test_medians_treat_a_missing_call_as_zero(self):
        rows = [{"wall": 1.0, "bazel query": 1.0}, {"wall": 3.0}, {"wall": 2.0}]
        self.assertEqual(sp.median_rows(rows), {"wall": 2.0, "bazel query": 0.0})

    def test_table_leaves_absent_cells_blank(self):
        table = sp.render({"head": {"wall": 1.5, "bazel query": 1.0}, "impacted": {"wall": 0.01}})
        self.assertEqual(
            table.splitlines(),
            ["| ms | head | impacted |", "|---|---:|---:|", "| wall | 1500 | 10 |", "| bazel query | 1000 |  |"],
        )


class PolyglotTest(unittest.TestCase):
    def test_packages_depend_only_on_earlier_ones(self):
        for index in range(200):
            self.assertTrue(all(0 <= dep < index for dep in gp.package_deps(index)))
        self.assertEqual(gp.package_deps(0), [])
        self.assertEqual(gp.package_deps(100), [14, 50, 99])


if __name__ == "__main__":
    unittest.main()
