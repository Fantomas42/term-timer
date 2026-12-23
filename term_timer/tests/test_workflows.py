"""Tests for the GitHub workflows guarding the repository."""
import os
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import tempfile
import textwrap
import unittest
from pathlib import Path

GITHUB = Path(__file__).parents[2] / '.github'

WORKFLOWS = GITHUB / 'workflows'

CALL = 'uses: ./.github/workflows/checks.yml'

USES = re.compile(r'^\s*(?:- )?uses: (\S+)(.*)$', re.MULTILINE)

PINNED = re.compile(r'^[\w.-]+/[\w./-]+@[0-9a-f]{40}$')

JOB = re.compile(r'^  ([\w-]+):$', re.MULTILINE)

RUN = re.compile(r'^      run: \|\n((?:        .*\n|\n)+)', re.MULTILINE)


def read_workflow(name: str) -> str:
    """
    Read a workflow of the repository.

    Args:
        name: The file name of the workflow.

    Returns:
        The content of the workflow.

    """
    return (WORKFLOWS / name).read_text(encoding='utf-8')


def split_jobs(workflow: str) -> dict[str, str]:
    """
    Split the jobs of a workflow into their own texts.

    Args:
        workflow: The content of the workflow.

    Returns:
        The text of each job, by its name.

    """
    jobs = workflow[workflow.index('\njobs:\n'):]
    names = list(JOB.finditer(jobs))
    ends = [match.start() for match in names[1:]] + [len(jobs)]

    return {
        match.group(1): jobs[match.end():end]
        for match, end in zip(names, ends, strict=True)
    }


def read_first_script(workflow: str, job: str) -> str:
    """
    Read the first script a job runs.

    Args:
        workflow: The file name of the workflow.
        job: The name of the job.

    Returns:
        The script, as the shell receives it.

    """
    scripts = RUN.findall(split_jobs(read_workflow(workflow))[job])

    return textwrap.dedent(scripts[0])


@unittest.skipUnless(
    WORKFLOWS.is_dir(), 'The workflows are only in the repository',
)
class TestWorkflows(unittest.TestCase):
    """The static checks have to block the CI and the release."""

    def test_checks_come_first(self) -> None:
        """Mypy and ruff block the CI, and the release before its build."""
        self.assertIn(CALL, read_workflow('kwalitee.yml'))
        release = split_jobs(read_workflow('release.yml'))
        self.assertIn(CALL, release['Checks'])
        self.assertIn('needs: Checks', release['Build'])
        self.assertIn('needs: Build', release['Publish'])

    def test_actions_pinned_by_sha(self) -> None:
        """Each outer action is pinned by a commit, its tag noted."""
        for path in WORKFLOWS.glob('*.yml'):
            for ref, comment in USES.findall(read_workflow(path.name)):
                if ref.startswith('./'):
                    continue
                with self.subTest(workflow=path.name, action=ref):
                    self.assertRegex(ref, PINNED)
                    self.assertRegex(comment, r'^ # v\d')

    def test_only_publish_holds_id_token(self) -> None:
        """The job holding the PyPI token runs no installed code."""
        release = read_workflow('release.yml')
        jobs = split_jobs(release)

        self.assertEqual(release.count('id-token'), 1)
        self.assertIn('id-token: write', jobs['Publish'])
        self.assertNotIn('run:', jobs['Publish'])
        self.assertEqual(
            [ref.split('@')[0] for ref, _ in USES.findall(jobs['Publish'])],
            ['actions/download-artifact', 'pypa/gh-action-pypi-publish'],
        )


@unittest.skipUnless(
    WORKFLOWS.is_dir(), 'The workflows are only in the repository',
)
class TestVersionScripts(unittest.TestCase):
    """A number is never the one of other code."""

    def setUp(self) -> None:
        """Make a repository whose version 0.1.0 is tagged."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / 'term_timer').mkdir()
        self.git('init', '--quiet')
        self.commit('0.1.0', 'first')
        self.git('tag', 'v0.1.0')

    def run_command(
            self, *command: str, **variables: str,
    ) -> 'subprocess.CompletedProcess[str]':
        """
        Run a command in the repository.

        Args:
            command: The program and its arguments.
            variables: Environment variables to add.

        Returns:
            What came of it.

        """
        environment = {
            name: value for name, value in os.environ.items()
            if not name.startswith(('GIT_', 'GITHUB_'))
        }
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            command, cwd=self.root, env={**environment, **variables},
            capture_output=True, text=True, timeout=30, check=False,
        )

    def git(self, *arguments: str) -> None:
        """Run git, without the settings of the user."""
        result = self.run_command(
            'git', '-c', 'user.name=t', '-c', 'user.email=t@example.org',
            '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false',
            *arguments, GIT_CONFIG_GLOBAL=os.devnull,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def commit(self, version: str, code: str) -> None:
        """Commit some code under a version."""
        (self.root / 'term_timer' / '__init__.py').write_text(
            f"__version__ = '{ version }'\n# { code }\n", 'utf-8',
        )
        self.git('add', 'term_timer')
        self.git('commit', '--quiet', '-m', code)

    def run_script(
            self, workflow: str, job: str, **variables: str,
    ) -> 'subprocess.CompletedProcess[str]':
        """
        Run the first script of a job, with the shell of GitHub.

        Returns:
            What came of it.

        """
        return self.run_command(
            'bash', '-e', '-c', read_first_script(workflow, job), **variables,
        )

    def test_tag_is_the_version(self) -> None:
        """A tag that is not the version stops the release."""
        for tag, code in (('v0.1.0', 0), ('v9.9.9', 1), ('0.1.0', 1)):
            with self.subTest(tag=tag):
                result = self.run_script(
                    'release.yml', 'Build', GITHUB_REF_NAME=tag,
                )
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual('::error::' in result.stdout, code == 1)

    def test_version_left_behind(self) -> None:
        """The number of a tag is refused to any other code."""
        def verdict() -> int:
            return self.run_script('kwalitee.yml', 'Version').returncode

        self.assertEqual(verdict(), 0)
        self.commit('0.1.0', 'second')
        self.assertEqual(verdict(), 1)
        self.commit('0.2.0.dev0', 'third')
        self.assertEqual(verdict(), 0)

    def test_version_not_found(self) -> None:
        """A version written otherwise is refused, never ignored."""
        path = self.root / 'term_timer' / '__init__.py'
        path.write_text('__version__ = "0.2.0"\n', 'utf-8')

        result = self.run_script('kwalitee.yml', 'Version')

        self.assertEqual(result.returncode, 1)
        self.assertIn('No __version__', result.stdout)
