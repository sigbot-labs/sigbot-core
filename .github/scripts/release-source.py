#!/usr/bin/env python3
"""Identify PR artifacts and require successful CI before promoting their tree."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path


class ReleaseSource:
    @staticmethod
    def metadata(number, sha, chart):
        if not re.fullmatch(r"[1-9][0-9]*", number) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Expected a PR number and full head SHA")
        version = re.search(r"^version:\s*(\S+)", chart, re.MULTILINE)[1]
        return {
            "dirty_tag": f"dirty-pr{number}-{sha[:8]}",
            "dirty_chart_version": f"{version}-dirty.pr{number}.g{sha[:8]}",
        }

    @staticmethod
    def successful_run(runs, number, sha):
        # GitHub can clear workflow_run.pull_requests after the PR merges.
        title = f"PR #{number} @ {sha}"
        candidates = [
            run for run in runs
            if run["head_sha"] == sha and run["display_title"] == title
        ]
        latest = max(candidates, key=lambda run: run["run_number"], default=None)
        if latest is None or latest["status"] != "completed" or latest["conclusion"] != "success":
            raise ValueError("The latest CI run for this PR head must have succeeded")
        return latest["id"]

    @classmethod
    def verify(cls, number, sha):
        subprocess.run(["git", "fetch", "origin", f"refs/pull/{number}/head"], check=True)
        head = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], text=True).strip()
        trees = [
            subprocess.check_output(["git", "rev-parse", f"{ref}^{{tree}}"], text=True)
            for ref in ("HEAD", "FETCH_HEAD")
        ]
        if head != sha or trees[0] != trees[1]:
            raise ValueError("The merged tree must equal the tested PR head tree")
        pages = json.loads(subprocess.check_output([
            "gh", "api", "--method", "GET", "--paginate", "--slurp",
            f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/ci.yml/runs",
            "-f", "event=pull_request", "-f", f"head_sha={sha}", "-f", "per_page=100",
        ], text=True))
        runs = [run for page in pages for run in page["workflow_runs"]]
        run_id = cls.successful_run(runs, number, sha)
        print(f"Promoting artifacts tested in CI run {run_id}.")

    @classmethod
    def main(cls):
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--verify-ci", action="store_true")
        args = parser.parse_args()
        number, sha = os.environ["PR_NUMBER"], os.environ["HEAD_SHA"]
        result = cls.metadata(number, sha, Path("deploy/helm/sigbot/Chart.yaml").read_text())
        if args.verify_ci:
            cls.verify(number, sha)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
            stream.write("".join(f"{key}={value}\n" for key, value in result.items()))


if __name__ == "__main__":
    ReleaseSource.main()
