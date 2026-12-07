"""Coverage for direct execution of workspace-confined toolchain commands."""

import tempfile
import unittest
from pathlib import Path

from app.modules.tools.command_approval import CommandRequest
from app.modules.tools.command_policy import workspace_command


class WorkspaceCommandPolicyTests(unittest.TestCase):
    """Allow trusted git/npm/pnpm work inside the workspace and stop everything else."""

    def setUp(self) -> None:
        """Create one workspace and one trusted toolchain root with fake binaries."""
        self.temporary = tempfile.TemporaryDirectory()
        base = Path(self.temporary.name)
        self.workspace = base / "workspace"
        self.system = base / "system"
        self.workspace.mkdir()
        self.system.mkdir()
        self.git = self.system / "git.exe"
        self.node = self.system / "node.exe"
        self.npm = self.system / "npm-cli.js"
        self.pnpm = self.system / "pnpm.cjs"
        for program in (self.git, self.node, self.npm, self.pnpm):
            program.touch()
        self.roots = (self.system,)

    def tearDown(self) -> None:
        """Remove the scratch tree."""
        self.temporary.cleanup()

    def request(self, executable: Path, *arguments: str, cwd: Path | None = None,
                standard_environment: bool = True) -> CommandRequest:
        """Build the same payload the managed Python process sends for one Popen event."""
        return CommandRequest(script=str(self.workspace / "task.py"), executable=str(executable),
                              arguments=list(arguments), cwd=str(cwd or self.workspace),
                              standard_environment=standard_environment)

    def git_command(self, *arguments: str, **options) -> str | None:
        """Classify a git invocation from the trusted installation."""
        return workspace_command(self.request(self.git, *arguments, **options), self.workspace, self.roots)

    def npm_command(self, *arguments: str, entry: Path | None = None, **options) -> str | None:
        """Classify a package-manager invocation, which reaches Popen as node plus its CLI entry."""
        return workspace_command(self.request(self.node, str(entry or self.npm), *arguments, **options),
                                 self.workspace, self.roots)

    def test_git_queries_and_commits_run_inside_workspace(self) -> None:
        """Every ordinary repository operation is allowed without a prompt."""
        for arguments in (
            ("status", "--short"),
            ("log", "-3", "--oneline"),
            ("show", "HEAD"),
            ("rev-parse", "--show-toplevel"),
            ("branch", "--show-current"),
            ("diff", "HEAD", "--", "src/app.py"),
            ("ls-files", "-z"),
            ("blame", "src/app.py"),
            ("remote", "-v"),
            ("config", "--get", "user.email"),
            ("add", "-A"),
            ("commit", "-m", "feat: 调整"),
            ("checkout", "main"),
            ("merge", "feature"),
            ("stash", "push", "-m", "wip"),
            ("tag", "-l"),
        ):
            with self.subTest(arguments=arguments):
                self.assertIsNotNone(self.git_command(*arguments))

    def test_git_redirections_and_execution_escalations_still_prompt(self) -> None:
        """Options that redirect the repository or run other programs are not silent."""
        for arguments in (
            ("-c", "core.pager=calc", "log"),
            ("--exec-path=C:/tmp", "status"),
            ("--git-dir=C:/other/.git", "status"),
            ("--work-tree=C:/other", "status"),
            ("--config-env=core.sshCommand=EVIL", "status"),
            ("diff", "--ext-diff"),
            ("diff", "--textconv"),
            ("log", "--output=report.txt"),
            ("grep", "-O", "needle"),
            ("grep", "-Ocalc", "needle"),
            ("push", "origin", "main"),
            ("pull", "--rebase"),
            ("fetch", "origin"),
            ("clone", "https://example.com/a.git", "vendor"),
            ("submodule", "update", "--init"),
            ("filter-branch", "--all"),
            ("bisect", "run", "make test"),
            ("clean", "-fdx"),
            ("reset", "--hard", "HEAD~1"),
            ("gc", "--prune=now"),
            ("worktree", "add", "../other"),
            ("config", "user.email", "a@b.c"),
            ("config", "--global", "user.email", "a@b.c"),
            ("remote", "add", "origin", "https://example.com/a.git"),
            ("stash", "drop"),
            ("ls-remote", "origin"),
        ):
            with self.subTest(arguments=arguments):
                self.assertIsNone(self.git_command(*arguments))

    def test_git_change_directory_stays_inside_workspace(self) -> None:
        """`-C` may only point at a directory inside the workspace."""
        nested = self.workspace / "packages" / "web"
        nested.mkdir(parents=True)
        self.assertIsNotNone(self.git_command("-C", str(nested), "status"))
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        self.assertIsNone(self.git_command("-C", str(outside), "status"))

    def test_package_manager_work_inside_workspace_is_allowed(self) -> None:
        """Installing, running scripts and reading metadata in the workspace need no prompt."""
        for arguments in (
            ("install",),
            ("ci",),
            ("run", "build"),
            ("test",),
            ("add", "react"),
            ("remove", "left-pad"),
            ("ls", "--depth=0"),
            ("view", "react", "version"),
            ("--version",),
        ):
            with self.subTest(arguments=arguments):
                self.assertIsNotNone(self.npm_command(*arguments))
        self.assertIsNotNone(self.npm_command("add", "react", entry=self.pnpm))
        self.assertIsNotNone(workspace_command(self.request(self.npm, "install"), self.workspace, self.roots))

    def test_global_and_remote_package_manager_actions_still_prompt(self) -> None:
        """Global installs, registry credentials and download-and-run helpers are not silent."""
        for arguments in (
            ("-g", "install", "typescript"),
            ("install", "--global", "typescript"),
            ("publish",),
            ("login",),
            ("adduser",),
            ("token", "list"),
            ("config", "set", "registry", "https://example.com"),
            ("exec", "--", "calc"),
            ("dlx", "create-app"),
            ("link",),
            ("--prefix", "C:/Windows/Temp", "install"),
            ("--registry", "https://example.com", "install"),
            ("--userconfig", "C:/tmp/.npmrc", "install"),
        ):
            with self.subTest(arguments=arguments):
                self.assertIsNone(self.npm_command(*arguments))

    def test_untrusted_executable_or_working_directory_is_not_silent(self) -> None:
        """A workspace-local binary or an outside working directory always prompts."""
        planted = self.workspace / "git.exe"
        planted.touch()
        self.assertIsNone(workspace_command(self.request(planted, "status"), self.workspace, self.roots))
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        self.assertIsNone(self.git_command("status", cwd=outside))
        self.assertIsNone(self.git_command("status", standard_environment=False))
        unknown = self.system / "bash.exe"
        unknown.touch()
        self.assertIsNone(workspace_command(self.request(unknown, "-c", "rm -rf /"), self.workspace, self.roots))
        self.assertIsNone(self.npm_command("install", entry=self.workspace / "npm-cli.js"))

    def test_workspace_manager_entry_must_come_from_trusted_root(self) -> None:
        """A repository-shipped npm CLI entry is never treated as the trusted one."""
        entry = self.workspace / "npm-cli.js"
        entry.touch()
        self.assertIsNone(self.npm_command("install", entry=entry))


if __name__ == "__main__":
    unittest.main()
