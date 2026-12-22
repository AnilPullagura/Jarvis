"""Local Git and GitHub CLI operations with strict confirmation gates."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


def _run_cmd(args: List[str], cwd: Optional[Path] = None, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
    )


class GitHubOperations:
    """
    Prepares and executes pull requests using local git and gh CLI.
    Never pushes or creates a PR without explicit confirmation.
    Prevents duplicate PR execution for the same (repo, branch, title).
    """

    def __init__(self, default_repo_path: Optional[Path | str] = None):
        self.default_repo_path = Path(default_repo_path).resolve() if default_repo_path else Path.cwd().resolve()
        self._created_pr_keys: Set[str] = set()

    def _resolve_repo(self, repo_path: Optional[str]) -> Path:
        return Path(repo_path).expanduser().resolve() if repo_path else self.default_repo_path

    def prepare_pr(
        self,
        title: str,
        body: str = "",
        base: str = "main",
        repo_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Inspect local repository status, branch, and commits ahead of base (read-only)."""
        cwd = self._resolve_repo(repo_path)
        branch_proc = _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)
        if branch_proc.returncode != 0:
            raise RuntimeError(f"Failed to inspect git branch: {branch_proc.stderr.strip()}")
        branch = branch_proc.stdout.strip()

        status_proc = _run_cmd(["git", "status", "--short"], cwd=cwd)
        status = status_proc.stdout.strip()

        log_proc = _run_cmd(["git", "log", f"{base}..HEAD", "--oneline"], cwd=cwd)
        commits = [line.strip() for line in log_proc.stdout.splitlines() if line.strip()] if log_proc.returncode == 0 else []

        return {
            "action": "github_prepare_pr",
            "repo_path": str(cwd),
            "branch": branch,
            "base": base,
            "status": status,
            "commits": commits,
            "title": title,
            "body": body,
            "requires_confirmation": True,
            "confirm_action": "pull_request_create",
        }

    def create_pr(
        self,
        title: str,
        body: str = "",
        base: str = "main",
        repo_path: Optional[str] = None,
        confirmed: bool = False,
    ) -> Dict[str, Any]:
        """Push branch and create PR ONLY after explicit confirmation."""
        cwd = self._resolve_repo(repo_path)
        proposal = self.prepare_pr(title=title, body=body, base=base, repo_path=str(cwd))
        if not confirmed:
            return proposal

        dedupe_key = f"{cwd}|{proposal['branch']}|{title.strip()}"
        if dedupe_key in self._created_pr_keys:
            raise RuntimeError(f"Duplicate pull request blocked for branch '{proposal['branch']}' and title '{title}'.")

        push_proc = _run_cmd(["git", "push", "-u", "origin", proposal["branch"]], cwd=cwd, timeout=60)
        if push_proc.returncode != 0:
            raise RuntimeError(f"git push failed: {push_proc.stderr.strip()}")

        pr_proc = _run_cmd(
            ["gh", "pr", "create", "--base", base, "--title", title, "--body", body or ""],
            cwd=cwd,
            timeout=60,
        )
        if pr_proc.returncode != 0:
            raise RuntimeError(f"gh pr create failed: {pr_proc.stderr.strip()}")

        pr_url = pr_proc.stdout.strip().splitlines()[-1].strip()
        self._created_pr_keys.add(dedupe_key)

        # Verify PR exists via gh CLI
        verify_proc = _run_cmd(["gh", "pr", "view", pr_url, "--json", "url,state,title"], cwd=cwd, timeout=30)
        verified = False
        if verify_proc.returncode == 0:
            try:
                info = json.loads(verify_proc.stdout)
                verified = bool(info.get("url"))
            except json.JSONDecodeError:
                verified = False

        return {
            "action": "github_create_pr",
            "branch": proposal["branch"],
            "base": base,
            "title": title,
            "url": pr_url,
            "verified": verified,
        }
