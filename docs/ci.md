# GitHub CI checks

The CI workflow is configured for pull requests, pushes to `main`, and manual dispatches on GitHub-hosted Ubuntu 24.04 x86-64. [Workflow configuration](../.github/workflows/ci.yml)

Both matrix entries were verified locally on an Apple silicon Mac with Linux arm64 containers. Re-running the local build and test commands on 2026-12-09 passed all 46 tests on CPython 3.13.18 and the installed-launcher smoke test on CPython 3.12.16, without skips. Hosted verification is pending. Actions was enabled in the private repository when checked, with zero workflows registered and no copy of this workflow on `main`. Manual dispatch requires the workflow on the default branch. Standard hosted runner usage in a private repository depends on the plan and account policies. [Acceptance results](experiments.md#mcp-protocol-and-python-matrix) · [Manual workflow dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow) · [GitHub Actions billing and usage](https://docs.github.com/en/actions/concepts/billing-and-usage)

| Check | What passes |
|---|---|
| Format and lint | Ruff 0.17.6 checks `harness` and `tests` in the 3.13.18 job. |
| Package | On CPython 3.12.16 and 3.13.18, the source distribution builds a wheel that installs into a clean environment using the lock. The checks verify GPL SPDX metadata and the exact `LICENSE` in both archives. |
| Image and runtime | Both jobs launch the installed wheel outside the checkout and open an actual stdio session with the `current` image. The 3.12.16 job checks initialization, tool listing, and image identity. The 3.13.18 job runs the full suite, including catalog tests for both images. An empty suite, a skipped test, or a failure fails its job. |
| Secret scan | Gitleaks 8.30.1 scans the Git index snapshot with its built-in rules. The step suppresses scanner output and fails on a finding or scanner error. |
| Dependency audit | pip-audit 2.10.1 checks both Python marker branches of `requirements.lock` against PyPI advisories. Findings and incomplete audits fail the job. |

CI uses `contents: read`, fixes action references to commit SHAs, and disables persisted checkout credentials. It runs with synthetic fixtures and keeps build outputs on the temporary runner. Manual release rehearsal prepares the candidate in the 3.13.18 job. Check both matrix results when assessing the rehearsal. [Release rehearsal](release.md) · [GitHub Actions security guidance](https://docs.github.com/en/actions/reference/security/secure-use)

Use a local Docker Unix socket for the local rehearsal. Image preparation can fetch its pinned inputs. The installed stdio tests use disposable local workers and synthetic playbooks, with worker networking disabled. Record the platform reported by Docker alongside each tested image ID. The image-source check below applies to the recorded local Linux arm64 exports. A hosted x86-64 run and an audit of any x86-64 release images are separate evidence. [Laboratory acceptance](acceptance.md) · [Offline image-source check](audit/README.md#recover-and-verify-the-harness-source)

## Reproduce the build and tests locally

Run from the repository root with uv 0.13.13, local Docker and BuildKit, and `/usr/bin/ssh-keygen` for the full suite. Run the block with its default CPython 3.13.18 for the full suite. Set `TEST_PYTHON=3.12.16` before running the block to check the second matrix entry. Docker image tags and build cache can persist locally.

```sh
(
  set -eu
  export UV_DEFAULT_INDEX=https://pypi.org/simple
  uvx --python 3.13.18 --no-build ruff@0.17.6 format --check harness tests
  uvx --python 3.13.18 --no-build ruff@0.17.6 check harness tests

  repo="$PWD"
  python_version=${TEST_PYTHON:-3.13.18}
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  uv venv --python "$python_version" "$work/venv"
  uv pip install --python "$work/venv/bin/python" --require-hashes --only-binary=:all: -r requirements.lock
  uv build --offline --python "$work/venv/bin/python" --no-build-isolation --out-dir "$work/dist"
  "$work/venv/bin/python" -I tests/check_distribution.py "$work/dist"
  shasum -a 256 "$work"/dist/*.whl "$work"/dist/*.tar.gz
  uv pip install --offline --python "$work/venv/bin/python" --no-deps "$work"/dist/*.whl
  uv pip check --python "$work/venv/bin/python"

  docker build --target current --tag ansible-agent-harness:ci-local .
  HARNESS_TEST_IMAGE=$(docker image inspect --format '{{.Id}}' ansible-agent-harness:ci-local)
  docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' ansible-agent-harness:ci-local
  cd "$work"
  HARNESS_TEST_IMAGE="$HARNESS_TEST_IMAGE" \
    "$work/venv/bin/python" -I - "$repo/tests" "$python_version" <<'PY'
import os
import sys
import unittest

loader = unittest.TestLoader()
if sys.argv[2] == "3.13.18":
    os.environ["HARNESS_TEST_PROFILES"] = "1"
    suite = loader.discover(sys.argv[1])
else:
    loader.testNamePatterns = ["*.test_installed_launcher_initializes_and_lists_tools"]
    suite = loader.discover(sys.argv[1], pattern="test_stdio.py")
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(int(result.testsRun == 0 or bool(result.skipped) or not result.wasSuccessful()))
PY
)
```

## Reproduce the security checks locally

The two dependency commands require access to the default PyPI advisory service.

```sh
(
  audit_failed=0
  for python_version in 3.12.16 3.13.18; do
    UV_DEFAULT_INDEX=https://pypi.org/simple \
      uvx --python "$python_version" --no-build pip-audit@2.10.1 --strict \
      --require-hashes --disable-pip --progress-spinner off -r requirements.lock || audit_failed=1
  done
  exit "$audit_failed"
)
```

Use the platform-specific Gitleaks 8.30.1 binary and verify its archive against the published release checksums. The scan below reads the index without modifying it. Stage new files first if you intend to include them in this snapshot. [Gitleaks release and checksums](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1)

Before distribution, separately review the proposed Git history and the contents of the actual packages and image layers. The CI index scan only covers files selected for that checkout. [Pre-publication checks](release.md#review-the-publication-inputs)

```sh
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  mkdir "$work/source"
  git checkout-index --all --prefix="$work/source/"
  printf '[extend]\nuseDefault = true\n' > "$work/gitleaks.toml"
  scan_exit=0
  gitleaks dir --config "$work/gitleaks.toml" --gitleaks-ignore-path "$work" \
    --ignore-gitleaks-allow --redact=100 --exit-code 23 --no-banner "$work/source" \
    >/dev/null 2>&1 || scan_exit=$?
  case "$scan_exit" in
    0) printf '%s\n' 'Gitleaks found no secrets in the Git index snapshot.' ;;
    23) printf '%s\n' 'Gitleaks detected potential secrets in the Git index snapshot.' ;;
    *) printf '%s\n' 'Gitleaks did not complete.' ;;
  esac
  exit "$scan_exit"
)
```
