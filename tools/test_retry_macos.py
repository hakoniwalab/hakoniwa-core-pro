"""Exercise retry decisions offline for fork PRs and main pushes."""

from contextlib import redirect_stdout
import io
import json
import os
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tools.ci import retry_macos as retry

ROOT = "repos/org/project"
RUN = f"{ROOT}/actions/runs/12"
CHECKS = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/{ROOT}/check-runs"


class RetryMacTest(unittest.TestCase):
    def setUp(self):
        self.run_data = dict(id=12, event="pull_request", workflow_id=42,
                             path=".github/workflows/build-manifest.yml", status="completed",
                             conclusion="failure", run_attempt=1, head_sha="abc",
                             head_branch="ci/a+b", pull_requests=[],
                             head_repository=dict(id=9, owner=dict(login="fork")),
                             html_url="https://github.com/org/project/actions/runs/12")
        self.main_sha = "abc"
        self.latest = [self.run_data.copy()]
        self.head = dict(repo=dict(id=9), ref="ci/a+b", sha="abc")
        self.pulls = [dict(number=5, base=dict(ref="main"), head=self.head)]
        self.jobs = [dict(id=84, name="Mac", status="completed", conclusion="cancelled", labels=["macos-15"],
                          steps=[], runner_id=0, runner_name="", check_run_url=f"{CHECKS}/901")]
        self.prior = self.jobs.copy()
        self.annotations = [
            dict(path=".github", annotation_level="failure", message=retry.NO_RUNNER),
            dict(path=".github", annotation_level="notice", message=retry.CAPACITY),
        ]
        self.post = self.enter_mock("run")
        self.get = self.enter_mock("check_output")
        self.get.side_effect = self.api

    def enter_mock(self, method):
        patch = mock.patch.object(retry.subprocess, method)
        self.addCleanup(patch.stop)
        return patch.start()

    def api(self, args, *, text):
        self.assertEqual(args[:2], ["gh", "api"])
        self.assertTrue(text)
        if args[2] != "--paginate":
            if args[2] == f"{ROOT}/git/ref/heads/main":
                return json.dumps({"object": {"sha": self.main_sha}})
            page = int(parse_qs(urlparse(args[2]).query)["page"][0])
            self.assertEqual(args[2], f"{ROOT}/actions/workflows/42/runs?branch=main&per_page=100&page={page}")
            return json.dumps(dict(workflow_runs=self.latest[(page - 1) * 100:page * 100]))
        path = args[3]
        if path == f"{RUN}/attempts/{self.run_data['run_attempt']}/jobs?per_page=100":
            rows = self.jobs
        elif path == f"{RUN}/attempts/1/jobs?per_page=100":
            rows = self.prior
        elif path == f"{ROOT}/actions/workflows/42/runs?event=pull_request&head_sha=abc&per_page=100":
            rows = self.latest
        elif path in (f"{CHECKS}/901/annotations?per_page=100", f"{CHECKS}/902/annotations?per_page=100"):
            rows = self.annotations
        else:
            self.assertEqual(path.split("?")[0], f"{ROOT}/pulls")
            self.assertEqual(parse_qs(urlparse(path).query),
                             dict(state=["open"], head=["fork:ci/a+b"]))
            rows = self.pulls
        return "\n".join(map(json.dumps, rows))

    def inspect(self, **options):
        with redirect_stdout(io.StringIO()) as output:
            message = retry.summarize(ROOT, self.run_data, **options)
        return output.getvalue() + message

    def main_push(self):
        self.run_data.update(event="push", head_branch="main", head_repository={"full_name": "org/project"},
                             path=".github/workflows/build-manifest.yml")
        self.latest = [self.run_data.copy()]

    def test_main_push_retries_only_current_attempt(self):
        self.main_push()
        for path in retry.WORKFLOWS:
            self.run_data["path"] = self.latest[0]["path"] = path
            self.inspect()
            self.post.assert_called_once_with(
                ["gh", "api", "--method", "POST", "--silent", f"{RUN}/rerun-failed-jobs"], check=True)
            self.post.reset_mock()
        for change in (dict(id=13), dict(status="queued"), dict(run_attempt=2)):
            with mock.patch.dict(self.latest[0], change):
                self.inspect()
                self.post.assert_not_called()
        self.main_sha = "newer"
        self.inspect()
        self.post.assert_not_called()

    def test_main_push_skips_unrelated_runs_across_pages(self):
        self.main_push()
        self.latest[:0] = [dict(self.run_data, id=15, event="pull_request",
                                head_repository={"full_name": "fork/project"})] * 100 + [
            dict(self.run_data, id=14, event="pull_request"),
            dict(self.run_data, id=13, head_repository={"full_name": "other/project"}),
        ]
        self.inspect()
        self.post.assert_called_once()
        self.post.reset_mock()
        self.latest.pop()
        self.inspect()
        self.post.assert_not_called()

    def test_newer_manual_main_run_blocks_push_retry(self):
        self.main_push()
        self.latest.insert(0, dict(self.run_data, id=13, event="workflow_dispatch", status="in_progress"))
        self.inspect()
        self.post.assert_not_called()

    def test_same_sha_on_other_branches_or_forks_is_independent(self):
        self.latest[:0] = [
            dict(self.run_data, id=16, head_repository=None),
            dict(self.run_data, id=15, head_repository=dict(id=99)),
            dict(self.run_data, id=14, head_branch="other"),
        ]
        self.inspect()
        self.post.assert_called_once()

    def test_same_head_with_different_base_needs_the_matching_pr(self):
        main = dict(number=5, base=dict(ref="main"))
        other = dict(number=8, base=dict(ref="release"))
        self.pulls.append(dict(other, head=self.head))
        self.latest[0]["pull_requests"] = [main]
        self.latest.insert(0, dict(self.run_data, id=23, pull_requests=[other]))
        for links in ([], [other], [dict(main, number=9)], [main, other]):
            with mock.patch.dict(self.run_data, pull_requests=links):
                self.inspect()
                self.post.assert_not_called()
        self.run_data["pull_requests"] = [main]
        self.inspect()
        self.post.assert_called_once()

    def test_partial_rerun_cannot_hide_an_earlier_failure(self):
        self.run_data["run_attempt"] = self.latest[0]["run_attempt"] = 2
        self.prior.append(dict(name="Windows", conclusion="failure"))
        self.assertIn("earlier", self.inspect())
        self.post.assert_not_called()
        self.jobs.append(dict(name="Windows", conclusion="success"))
        self.inspect()
        self.post.assert_called_once()

    def test_out_of_scope_push(self):
        self.main_push()
        for change in (dict(head_branch="feature"), dict(head_repository=None),
                       dict(head_repository={"full_name": "fork/project"}), dict(run_attempt=3)):
            with self.subTest(change=change), mock.patch.dict(self.run_data, change):
                self.inspect()
                self.post.assert_not_called()

    def test_other_platforms_are_counted_only(self):
        for platform in ("ubuntu", "windows"):
            self.jobs[0]["labels"] = [platform + "-latest"]
            self.assertIn(f"Cancelled before startup ({platform}): 1", self.inspect())
            self.post.assert_not_called()

    def test_retries_only_failed_jobs_in_one_request(self):
        self.jobs += [dict(self.jobs[0], id=85, labels=["macos-latest"], check_run_url=f"{CHECKS}/902"),
                      dict(name="Linux", conclusion="success"), dict(name="Other", conclusion="skipped")]
        for attempt in (1, 2):
            self.run_data["run_attempt"] = self.latest[0]["run_attempt"] = attempt
            self.assertIn("2 cancelled, 1 skipped, 1 success", self.inspect())
            paths = [call.args[0][3] for call in self.get.call_args_list if "--paginate" in call.args[0]]
            for check in (901, 902):
                self.assertIn(f"{CHECKS}/{check}/annotations?per_page=100", paths)
            self.post.assert_called_once_with(
                ["gh", "api", "--method", "POST", "--silent", f"{RUN}/rerun-failed-jobs"], check=True)
            self.post.reset_mock()
            self.get.reset_mock()

    def test_missing_or_foreign_check_url_stops_before_annotation_lookup(self):
        for url in (None, f"{CHECKS}/invalid", f"{CHECKS}/901?redirect=1",
                    "https://api.github.com/repos/org/another/check-runs/901",
                    f"https://example.org/{ROOT}/check-runs/901"):
            with self.subTest(url=url), mock.patch.dict(self.jobs[0], check_run_url=url):
                self.inspect()
                self.get.assert_called_once()
                self.post.assert_not_called()
                self.get.reset_mock()

    def test_other_events_and_manual_or_exhausted_runs(self):
        for change in (dict(event="push"), dict(event="workflow_dispatch"), dict(path="other.yml"),
                       dict(status="queued"), dict(run_attempt=3), dict(conclusion="cancelled"),
                       dict(conclusion="action_required"), dict(head_repository=None)):
            with self.subTest(change=change), mock.patch.dict(self.run_data, change):
                self.inspect()
                self.post.assert_not_called()

    def test_any_other_failure_vetoes_retry(self):
        for change in (dict(labels=["ubuntu-latest"]), dict(labels=["self-hosted", "macos-15"]),
                       dict(steps=[{}]), dict(runner_id=1), dict(runner_name="Mac"),
                       dict(conclusion="failure"), dict(conclusion="timed_out"),
                       dict(status="in_progress", conclusion=None)):
            with self.subTest(change=change):
                self.jobs[1:] = [dict(self.jobs[0], id=85, **change)]
                self.inspect()
                self.post.assert_not_called()

    def test_both_github_annotations_required(self):
        for annotation in self.annotations:
            with mock.patch.dict(annotation, path="test.py"):
                self.inspect()
                self.post.assert_not_called()

    def test_pr_updated_or_fork_deleted(self):
        for change in (dict(sha="new"), dict(repo=None), dict(repo=dict(id=8)), dict(ref="other")):
            with mock.patch.dict(self.head, change):
                self.inspect()
                self.post.assert_not_called()

    def test_superseded_run_or_manual_retry(self):
        for change in (dict(id=13), dict(run_attempt=2), dict(status="queued")):
            with mock.patch.dict(self.latest[0], change):
                self.inspect()
                self.post.assert_not_called()

    def test_success_empty_run_and_dry_run(self):
        self.assertIn("Would retry", self.inspect(dry_run=True))
        self.jobs.clear()
        self.assertIn("No jobs", self.inspect())
        self.run_data["conclusion"] = "success"
        self.jobs.append(dict(conclusion="success"))
        self.assertIn("1 success", self.inspect())
        self.post.assert_not_called()
