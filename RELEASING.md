# Releasing term-timer

A version is published to PyPI by pushing a tag `vX.Y.Z`: the workflow
`.github/workflows/release.yml` checks, tests, builds and uploads it. The
branches follow git-flow: work lands on `develop`, a release is merged
into `master` and tagged there. The package is pure Python: a source
distribution and one wheel, for every platform.

## Before

1. `develop` is green: the Kwalitee workflow passes, and locally
   `pytest term_timer`, `mypy term_timer --strict`, `ruff check`,
   `python -m term_timer.interface.design lint`.
2. The version of **cubing-algs** that term-timer needs is on PyPI, and
   the floor `cubing_algs>=` of `pyproject.toml` names it. The CI and the
   workstation install cubing-algs from its `develop` branch, users do
   not: the release is tested with the version of PyPI, and fails when
   that one falls short.
3. Pick the number. Between two releases `develop` carries a development
   number, `X.Y.Z.dev0`: the job **Version** of the Kwalitee workflow
   fails when `v` + `__version__` is the tag of other code.

## Release

1. `git flow release start X.Y.Z` (or a branch `release/vX.Y.Z` from
   `develop`).
2. Set `__version__ = 'X.Y.Z'` in `term_timer/__init__.py`, the only
   place the version is written (`pyproject.toml` reads it).
3. Commit `Bumping to version X.Y.Z`, then finish the release: merge into
   `master` and back into `develop`, tag the merge commit of `master`
   with `git tag -a vX.Y.Z -m 'term-timer vX.Y.Z'`.
4. Push `master`, `develop`, then the tag: `git push origin vX.Y.Z`. The
   tag starts the release; it must be exactly `v` followed by
   `__version__`.

## What the workflow does

- **Checks**: mypy `--strict` and ruff, as in the CI.
- **Build**: compares the tag to `v` + `__version__`, runs the test
  suite, builds the packages and keeps them as the artifact `dist`.
- **Publish** only downloads that artifact and uploads it to PyPI. It
  alone holds the `id-token: write` permission (trusted publishing) and
  the `pypi` environment; it runs no code of the project nor of its
  dependencies.

## When it fails

- **Checks or Build failed**: nothing reached PyPI. Fix the code, delete
  the tag (`git tag -d vX.Y.Z`, `git push origin :refs/tags/vX.Y.Z`) and
  tag the fixed commit again.
- **Publish cut in the middle**: on the page of the run, *Re-run failed
  jobs*. The same artifact is uploaded again, `skip-existing` skips the
  files already there.

## After

1. In a fresh virtualenv: `pip install term-timer==X.Y.Z`, then
   `term-timer --help`.
2. Move `develop` past the version: set `__version__` to
   `X.Y.(Z+1).dev0` and commit `Start the development of X.Y.(Z+1)`.
   Until then the Kwalitee workflow fails on any commit that changes the
   code.

A broken version is **yanked** on PyPI (*Manage → Releases → Options →
Yank*), never deleted: its number can never be uploaded again. Release a
fixed one.
