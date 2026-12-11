import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import helpers

from preflight import codetrace, config, mcp, report, store


def git(path, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="Dev", GIT_AUTHOR_EMAIL="d@x", GIT_COMMITTER_NAME="Dev",
               GIT_COMMITTER_EMAIL="d@x")
    return subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, env=env).stdout.decode().strip()


def commit(path, msg, name):
    with open(os.path.join(path, name), "a") as f:
        f.write(msg + "\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", msg)
    return git(path, "rev-parse", "HEAD")


def call(_tool, **args):
    r = mcp.call_tool(_tool, args)
    text = r["content"][0]["text"]
    if r.get("isError"):
        raise AssertionError(text)
    return json.loads(text)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class CodeTraceTests(unittest.TestCase):
    """develop: ABC-1, ABC-2, abc-1, ABC-9, merge of feature/ABC-3 (two keyless commits), one keyless commit.
    master: only the first ABC-1 commit, plus an ABC-7 hotfix. release/1.0: up to the second ABC-1 commit.
    tag 1.1 (annotated): develop's tip."""

    @classmethod
    def setUpClass(cls):
        cls.repo = tempfile.mkdtemp(prefix="repo-", dir=os.path.dirname(os.environ["PREFLIGHT_HOME"]))
        r = cls.repo
        git(r, "init", "-q", "-b", "develop")
        commit(r, "ABC-1 first part", "a.txt")
        git(r, "branch", "master")
        commit(r, "ABC-2 other work", "b.txt")
        commit(r, "[abc-1] second part", "a.txt")
        git(r, "branch", "release/1.0")
        commit(r, "Merge ABC-9 umbrella", "c.txt")  # a normal commit whose subject says Merge
        git(r, "checkout", "-q", "-b", "feature/x")
        commit(r, "fix typo", "d.txt")
        commit(r, "more work", "d.txt")
        git(r, "checkout", "-q", "develop")
        git(r, "merge", "-q", "--no-ff", "feature/x", "-m", "Merge feature/ABC-3 into develop")
        cls.keyless = commit(r, "quick change", "e.txt")
        commit(r, "abc 12 written loosely", "g.txt")
        commit(r, "ABC-20,21 / 22 one line for three", "h.txt")
        commit(r, "PR-00096079 JAVA-21 upgrade", "i.txt")  # not issue keys: stays keyless
        git(r, "tag", "-a", "1.1", "-m", "release 1.1")
        git(r, "checkout", "-q", "master")
        commit(r, "ABC-7 hotfix", "f.txt")
        git(r, "checkout", "-q", "develop")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.repo, True)

    def setUp(self):
        helpers.reset()
        codetrace._repos.clear()
        codetrace._sets.clear()

        def fn(cfg):
            cfg["code_repos"] = codetrace.check_repos([{"name": "app", "path": self.repo, "branches": "develop, master, nope"}])
        config.update(fn)
        with store.connect() as con:
            con.execute("INSERT INTO issues (key, project, summary, type, status, status_cat, local) "
                        "VALUES ('ABC-1','ABC','Trend report','Story','In Test','indeterminate',0)")
        self.pid = store.create_package("Kargo 3.4")
        store.add_to_package(self.pid, ["ABC-1"])

    def test_trace_branches_merges_and_releases(self):
        t = codetrace.trace(["ABC-1", "ABC-2", "ABC-3", "ABC-5"])
        self.assertEqual({k: len(v) for k, v in t["keys"]["ABC-1"].items()}, {"app/develop": 2, "app/master": 1})
        self.assertEqual(list(t["keys"]["ABC-2"]), ["app/develop"])
        self.assertEqual(t["keys"]["ABC-5"], {})
        # keyless commits brought in by "Merge feature/ABC-3" count for ABC-3
        how = sorted(c["how"] for c in t["keys"]["ABC-3"]["app/develop"])
        self.assertEqual(how, ["merge", "merge", "message"])
        branches = {b["name"]: b["missing"] for b in t["repos"][0]["branches"]}
        self.assertEqual(branches, {"develop": False, "master": False, "nope": True})
        self.assertEqual(sorted(t["releases"]["ABC-1"]["app"]), ["1.1", "release/1.0"])
        self.assertEqual(t["releases"]["ABC-3"]["app"], ["1.1"])
        self.assertEqual(codetrace.refs_of("app")["releases"][:2], ["1.1", "release/1.0"])
        # a known project's key written without the dash still counts (ABC is in Radar's issues)
        self.assertEqual(list(codetrace.trace(["ABC-12"])["keys"]["ABC-12"]), ["app/develop"])
        self.assertEqual({k: list(v) for k, v in codetrace.trace(["ABC-21", "ABC-22"])["keys"].items()},
                         {"ABC-21": ["app/develop"], "ABC-22": ["app/develop"]})

    def test_compare_per_issue(self):
        c = codetrace.compare("app", "master", "develop")
        self.assertEqual(sorted(g["key"] for g in c["not_moved"]), ["ABC-12", "ABC-2", "ABC-20", "ABC-21", "ABC-22", "ABC-3", "ABC-9"])
        # ABC-1: its first commit is on master, the second is not -> partly moved, not "on both"
        self.assertEqual([(g["key"], g["left"]) for g in c["partly"]], [("ABC-1", 1)])
        self.assertEqual(c["partly"][0]["left_commits"][0]["subject"], "[abc-1] second part")
        self.assertEqual(c["moved"], [])
        self.assertEqual([g["key"] for g in c["base_only"]], ["ABC-7"])
        # merge-attributed ones are not keyless; PR-00096079 / JAVA-21 are not issue keys
        self.assertEqual([k["subject"] for k in c["keyless"]], ["PR-00096079 JAVA-21 upgrade", "quick change"])
        self.assertEqual(c["keyless"][1]["files"], ["e.txt"])
        # a commit linked by hand counts for the issue from then on
        codetrace.link_commit("app", self.keyless[:9], "ABC-2")
        c = codetrace.compare("app", "master", "develop")
        self.assertEqual([k["subject"] for k in c["keyless"]], ["PR-00096079 JAVA-21 upgrade"])
        self.assertIn("linked", [x["how"] for x in next(g for g in c["not_moved"] if g["key"] == "ABC-2")["commits"]])
        self.assertEqual(codetrace.links_for_key("ABC-2")[0]["sha"], self.keyless)
        codetrace.unlink_commit("app", self.keyless[:9], "ABC-2")
        self.assertEqual(codetrace.links_for_key("ABC-2"), [])
        with self.assertRaises(ValueError):
            codetrace.link_commit("app", "deadbeef", "ABC-2")  # not in the repo
        with self.assertRaises(ValueError):
            codetrace.compare("app", "master", "nope")

    def test_one_line_summaries(self):
        r = codetrace.save_lines([{"key": "abc-2", "line": "  Trend report" + chr(10) + " gets a filter  "}, {"key": "ABC-3", "line": "x"}])
        self.assertEqual(r, {"saved": 2, "removed": 0})
        self.assertEqual(codetrace.lines_for(["ABC-2"])["ABC-2"]["line"], "Trend report gets a filter")
        with self.assertRaises(ValueError):
            codetrace.save_lines([{"key": "ABC-2", "line": "y" * (codetrace.LINE_MAX + 1)}])
        with self.assertRaises(ValueError):
            codetrace.save_lines([{"key": "not a key", "line": "y"}])
        self.assertEqual(codetrace.save_lines([{"key": "ABC-3", "line": ""}]), {"saved": 0, "removed": 1})
        g = codetrace.attach_lines([{"key": "ABC-2", "last": "2000-01-01"}, {"key": "ABC-2", "last": "2999-01-01"}, {"key": "ABC-3", "last": "x"}])
        self.assertEqual([x.get("line_stale") for x in g], [False, True, None])  # a later commit marks the line stale
        self.assertEqual(g[0]["line_by"], "analyst")

    def test_fit_check_and_suggestions(self):
        codetrace.save_lines([{"key": "ABC-2", "line": "uymuyor: commit'ler başka iş", "fit": "mismatch", "fit_key": "abc-1"}], by="agent")
        codetrace.save_lines([{"key": "ABC-2", "line": "Edited by hand"}])  # the analyst's edit keeps the fit check
        ln = codetrace.lines_for(["ABC-2"])["ABC-2"]
        self.assertEqual((ln["line"], ln["fit"], ln["fit_key"], ln["by"]), ("Edited by hand", "mismatch", "ABC-1", "analyst"))
        with self.assertRaises(ValueError):
            codetrace.save_lines([{"key": "ABC-2", "line": "x", "fit": "maybe"}])
        d = codetrace.issue_detail("ABC-3")
        self.assertEqual(d["jira"]["summary"], None)  # not in Radar
        self.assertEqual(d["repos"][0]["count"], 3)   # the merge commit's own message + the two keyless commits it brought
        self.assertEqual(len(d["repos"][0]["commits"][0]["sha"]), 40)
        self.assertEqual(codetrace.issue_detail("ABC-1")["jira"]["summary"], "Trend report")
        # the AI suggests the issue of a keyless commit; linking settles it
        codetrace.suggest_links([{"repo": "app", "sha": self.keyless[:8], "key": "ABC-9"}])
        kl = {k["full"]: k for k in codetrace.compare("app", "master", "develop")["keyless"]}
        self.assertEqual(kl[self.keyless]["suggest"], "ABC-9")
        with self.assertRaises(ValueError):
            codetrace.suggest_links([{"repo": "app", "sha": "deadbeef", "key": "ABC-9"}])
        codetrace.dismiss_suggestion("app", self.keyless[:8])
        self.assertFalse(any("suggest" in k for k in codetrace.compare("app", "master", "develop")["keyless"]))
        codetrace.suggest_links([{"repo": "app", "sha": self.keyless, "key": "ABC-9"}])
        codetrace.link_commit("app", self.keyless, "ABC-9")
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM code_suggest").fetchone()[0], 0)

    def test_package_target(self):
        store.add_to_package(self.pid, ["ABC-3", "ABC-5"])
        codetrace.set_target(self.pid, "app", "release/1.0")
        s = codetrace.package_status(self.pid, ["ABC-1", "ABC-3", "ABC-5"])
        self.assertEqual(s["in_target"], {"ABC-1": {"app": True}, "ABC-3": {"app": False}})  # ABC-5: no commits
        self.assertEqual(s["missing"], ["ABC-3"])
        codetrace.set_target(self.pid, "app", "1.1")
        self.assertEqual(codetrace.package_status(self.pid, ["ABC-1", "ABC-3"])["missing"], [])
        with self.assertRaises(ValueError):
            codetrace.set_target(self.pid, "other", "1.1")
        store.delete_package(self.pid)
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM code_targets").fetchone()[0], 0)

    def test_repo_validation(self):
        with self.assertRaises(ValueError):
            codetrace.check_repos([{"path": self.repo, "branches": "--upload-pack=x"}])
        with self.assertRaises(ValueError):
            codetrace.check_repos([{"path": self.repo}, {"path": self.repo}])  # same name twice
        self.assertEqual(codetrace.check_repos([{"path": self.repo}])[0]["branches"], codetrace.DEFAULT_BRANCHES)
        missing = codetrace.trace(["ABC-1"], {"code_repos": [{"name": "x", "path": self.repo + "-gone", "branches": ["develop"]}]})
        self.assertEqual(missing["repos"][0]["error"], "Not a git folder.")

    def test_check_notes(self):
        c = codetrace.save_check(self.pid, "abc-1", verdict="present", note="  Gate change goes to Kargo.  ")
        self.assertEqual((c["verdict"], c["note"], c["by"]), ("present", "Gate change goes to Kargo.", "analyst"))
        self.assertEqual(c["branches"], {"app/develop": 2, "app/master": 1})  # snapshot at check time
        c = codetrace.save_check(self.pid, "ABC-1", note="Shorter.")
        self.assertEqual(c["verdict"], "present")  # left out = kept
        with self.assertRaises(ValueError):
            codetrace.save_check(self.pid, "ABC-2", verdict="present")  # not in the package
        with self.assertRaises(ValueError):
            codetrace.save_check(self.pid, "ABC-1", note="x" * (codetrace.NOTE_MAX + 1))
        with self.assertRaises(ValueError):
            codetrace.save_check(self.pid, "ABC-1", verdict="maybe")
        self.assertEqual(codetrace.checks_for_key("ABC-1")[0]["package_name"], "Kargo 3.4")
        html = report.package_html(self.pid)
        self.assertIn("Code check", html)
        self.assertIn("Shorter.", html)
        self.assertIn("In code", html)
        store.delete_package(self.pid)
        self.assertEqual(codetrace.checks_for_key("ABC-1"), [])

    def test_bridge_tools(self):
        names = {t["name"] for t in mcp.tool_list()}
        self.assertTrue({"code_trace", "code_check_read", "code_check_write", "code_compare"} <= names)
        t = call("code_trace", keys=["ABC-1"])
        self.assertEqual(t["repos"][0]["path"], os.path.normpath(self.repo))
        self.assertIn("develop", [b["git_ref"] for b in t["repos"][0]["branches"]])
        w = call("code_check_write", package_id=self.pid, key="ABC-1", verdict="partial", note="Only develop has the second part.")
        self.assertEqual(w["verdict"], "partial")
        r = call("code_check_read", package_id=self.pid)
        self.assertEqual(r["issues"][0]["verdict"], "partial")
        self.assertEqual(r["issues"][0]["branches"], {"app/develop": 2, "app/master": 1})
        self.assertEqual(sorted(r["issues"][0]["releases"]["app"]), ["1.1", "release/1.0"])
        self.assertEqual(codetrace.checks_for_package(self.pid)["ABC-1"]["by"], "agent")
        self.assertEqual(call("package_read", package_id=self.pid)["issues"][0]["code_check"]["verdict"], "partial")
        e = mcp.call_tool("code_check_write", {"package_id": self.pid, "key": "ABC-1", "note": "y" * 2000})
        self.assertTrue(e.get("isError"))
        c = call("code_compare", repo="app", base="master", target="develop")
        self.assertEqual(sorted(g["key"] for g in c["not_moved"]), ["ABC-12", "ABC-2", "ABC-20", "ABC-21", "ABC-22", "ABC-3", "ABC-9"])
        self.assertEqual(c["partly"][0]["key"], "ABC-1")
        self.assertEqual(c["path"], os.path.normpath(self.repo))
        self.assertEqual(call("code_lines_write", items=[{"key": "ABC-2", "line": "Rapor ekranına filtre geldi"}])["saved"], 1)
        c = call("code_compare", repo="app", base="master", target="develop")
        g = next(x for x in c["not_moved"] if x["key"] == "ABC-2")
        self.assertEqual((g["line"], g["line_by"], g["line_stale"]), ("Rapor ekranına filtre geldi", "agent", False))
        self.assertTrue(mcp.call_tool("code_lines_write", {"items": [{"key": "ABC-2", "line": "z" * 300}]}).get("isError"))
        self.assertEqual(call("code_lines_write", items=[{"key": "ABC-2", "line": "uymuyor", "fit": "mismatch", "fit_key": "ABC-1"}])["saved"], 1)
        g = next(x for x in call("code_compare", repo="app", base="master", target="develop")["not_moved"] if x["key"] == "ABC-2")
        self.assertEqual((g["fit"], g["fit_key"]), ("mismatch", "ABC-1"))
        d = call("code_issue_detail", key="ABC-1")
        self.assertEqual((d["jira"]["summary"], d["line"]["fit"] if "line" in d else ""), ("Trend report", ""))
        self.assertEqual(call("code_link_suggest", items=[{"repo": "app", "sha": self.keyless, "key": "ABC-9"}])["saved"], 1)
        self.assertTrue(mcp.call_tool("code_link_suggest", {"items": [{"repo": "app", "sha": "0000000", "key": "ABC-9"}]}).get("isError"))


if __name__ == "__main__":
    unittest.main()
