"""Tests for the project page's readings that need no door: run with python3 -m unittest discover -s tests."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "projects"))
import doors


class WholeRepoRoot(unittest.TestCase):
    def test_empty_root_reads_every_tracked_file(self):
        with tempfile.TemporaryDirectory() as d:
            git = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
            git("init", "-q", "-b", "main")
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "README.md"), "w").write("a\nb\n")
            open(os.path.join(d, "src", "x.py"), "w").write("1\n2\n3\n")
            git("add", ".")
            git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "init")
            lines, err = doors.git_lines(d, "main", [""])
            self.assertIsNone(err)
            self.assertEqual(lines, {"README.md": 2, "src/x.py": 3})
            doc = "| File | What | Lines | Source |\n|--|--|--|--|\n| `src/` | code | 3 | ours |\n| `README.md` | words | 2 | ours |\n"
            rows = doors.file_rows(doc, lines, {"root": "", "uncovered": []})["rows"]
            self.assertEqual([(r["name"], r["now"]) for r in rows], [("src/", 3), ("README.md", 2)])


if __name__ == "__main__":
    unittest.main()


class ServerNames(unittest.TestCase):
    def test_a_server_shows_by_name_whether_a_name_or_a_record(self):
        import build
        self.assertEqual([build.server_name(x) for x in ("box-a", {"server": "box-b", "role": "app"}, {"host": "h"}, {"x": 1})],
                         ["box-a", "box-b", "h", '{"x": 1}'])
