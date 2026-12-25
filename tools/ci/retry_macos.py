"""Summarize PR and main push checks and retry only jobs that never acquired a hosted Mac."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlencode


WORKFLOWS = {
    ".github/workflows/build-manifest.yml",
}
MAX_ATTEMPTS = 3  # Includes the initial run and any manual retries.
NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"
CAPACITY = "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."


def pages(path, key=""):
    output = subprocess.check_output(
        ["gh", "api", "--paginate", path, "--jq", f".{key}[] | @json"], text=True
    )
    return [json.loads(line) for line in output.splitlines()]


def unassigned_mac(root, job):
    if not (
        job["status"] == "completed" and job["conclusion"] == "cancelled"
        and job["labels"] in (["macos-15"], ["macos-latest"])
        and job["steps"] == [] and job["runner_id"] == 0 and not job["runner_name"]
    ):
        return False
    # A job ID is not a check-run ID. Only use a check URL for this repository.
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    prefix = f"{api}/{root}/check-runs/"
    url = job.get("check_run_url") or ""
    if not url.startswith(prefix) or not url[len(prefix):].isdecimal():
        return False
    annotations = pages(f"{url}/annotations?per_page=100")
    messages = {(a["annotation_level"], a["message"]) for a in annotations if a["path"] == ".github"}
    return {("failure", NO_RUNNER), ("notice", CAPACITY)} <= messages


def latest_pr_run(root, run, path):
    # Fork runs often lack pull_requests. Look across all bases so a
    # second PR from the exact same source cannot masquerade as main.
    repo = run["head_repository"]
    if not repo:
        return None
    query = urlencode({"state": "open", "head": f'{repo["owner"]["login"]}:{run["head_branch"]}'})
    pulls = [
        p for p in pages(f"{root}/pulls?{query}")
        if (p["head"]["repo"] or {}).get("id") == repo["id"]
        and p["head"]["ref"] == run["head_branch"] and p["head"]["sha"] == run["head_sha"]
    ]
    main = [p["number"] for p in pulls if p["base"]["ref"] == "main"]
    if len(main) != 1:
        return None

    def matches(candidate):
        if (candidate["head_branch"] != run["head_branch"]
                or (candidate["head_repository"] or {}).get("id") != repo["id"]):
            return False
        links = candidate.get("pull_requests") or []
        if not links:
            return len(pulls) == 1
        return (len(links) == 1 and links[0]["number"] == main[0]
                and links[0]["base"]["ref"] == "main")

    if not matches(run):
        return None
    query = urlencode({"event": "pull_request", "head_sha": run["head_sha"], "per_page": 100})
    runs = pages(f"{path}?{query}", "workflow_runs")
    return next((candidate for candidate in runs if matches(candidate)), None)


def latest_main_run(root, path):
    # A fork PR can also have head_branch=main. Only push and dispatch
    # runs from this repository share the main ref's concurrency group.
    page = 1
    while True:
        url = f"{path}?branch=main&per_page=100&page={page}"
        runs = json.loads(subprocess.check_output(["gh", "api", url], text=True))["workflow_runs"]
        for candidate in runs:
            repo = (candidate["head_repository"] or {}).get("full_name")
            if (candidate["event"] in ("push", "workflow_dispatch")
                    and candidate["head_branch"] == "main" and root == f"repos/{repo}"):
                return candidate
        if len(runs) < 100:
            return None
        page += 1


def still_current(root, run):
    path = f'{root}/actions/workflows/{run["workflow_id"]}/runs'
    if run["event"] == "push":
        # A newer commit may have skipped this workflow due to path filters.
        ref = json.loads(subprocess.check_output(["gh", "api", f"{root}/git/ref/heads/main"], text=True))
        if ref["object"]["sha"] != run["head_sha"]:
            return False
        latest = latest_main_run(root, path)
    else:
        latest = latest_pr_run(root, run, path)
    return bool(latest) and all(latest[key] == run[key] for key in (
        "id", "run_attempt", "status", "conclusion", "head_sha", "head_branch",
    ))


def covers_prior_failures(api, attempt, jobs):
    # A partial manual rerun can omit a failure that rerun-failed-jobs
    # would pick up. Require a current result for each such job name,
    # including all siblings when the matrix uses duplicate display names.
    if attempt == 1:
        return True
    current = Counter(j["name"] for j in jobs)
    for earlier in range(1, attempt):
        prior = pages(f"{api}/attempts/{earlier}/jobs?per_page=100", "jobs")
        counts = Counter(j["name"] for j in prior)
        if not prior or any(
            j["conclusion"] not in ("success", "skipped") and current[j["name"]] < counts[j["name"]]
            for j in prior
        ):
            return False
    return True


def summarize(root, run, *, dry_run=False):
    if run["path"] not in WORKFLOWS or run["status"] != "completed":
        return "Outside the monitored workflows."
    if run["event"] == "push":
        repo = (run["head_repository"] or {}).get("full_name")
        if run["head_branch"] != "main" or root != f"repos/{repo}":
            return "Outside this repository's main branch."
    elif run["event"] != "pull_request":
        return "Outside the monitored events."
    attempt = run["run_attempt"]
    api = f'{root}/actions/runs/{run["id"]}'
    jobs = pages(f"{api}/attempts/{attempt}/jobs?per_page=100", "jobs")
    counts = Counter(j["conclusion"] or j["status"] for j in jobs)
    print(f'### [{run["path"]} · attempt {attempt}]({run["html_url"]}/attempts/{attempt})\n')
    print(", ".join(f"{n} {result}" for result, n in sorted(counts.items())) or "No jobs.")

    # Show unstarted cancellations by OS without assuming a capacity incident.
    for os_name in ("macos", "windows", "ubuntu"):
        count = sum(
            j["conclusion"] == "cancelled" and not j.get("runner_id") and not j.get("steps")
            and any(label.startswith(os_name + "-") for label in j.get("labels", []))
            for j in jobs
        )
        if count:
            print(f"\nCancelled before startup ({os_name}): {count}")

    if run["conclusion"] != "failure":
        return "No retry needed." if run["conclusion"] == "success" else "Run ineligible for retry."
    if attempt >= MAX_ATTEMPTS:
        return "Retry limit reached."
    # The rerun endpoint retries ALL failed jobs. A single other failure vetoes it.
    failed = [j for j in jobs if j["conclusion"] not in ("success", "skipped")]
    if not failed or not all(unassigned_mac(root, j) for j in failed):
        return "Could not attribute every failure to macOS capacity. No retry."
    if not covers_prior_failures(api, attempt, jobs):
        return "An earlier failure is missing from this attempt. No retry."
    if not still_current(root, run):
        return "PR closed, head changed or run superseded. No retry."
    if dry_run:
        return f"Would retry {len(failed)} unstarted macOS job(s)."
    subprocess.run(["gh", "api", "--method", "POST", "--silent", f"{api}/rerun-failed-jobs"], check=True)
    return f"Requested retry of {len(failed)} unstarted macOS job(s)."


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    print(summarize(f'repos/{os.environ["GITHUB_REPOSITORY"]}', event["workflow_run"]))
