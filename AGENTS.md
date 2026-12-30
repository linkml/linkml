# Claude Code Notes for LinkML

## Project Structure

This is a UV workspace monorepo that publishes **two PyPI packages**:

| Package | Source | Tests | PyPI |
| `linkml` | `packages/linkml/src/linkml/` | `tests/linkml/` | [linkml](https://pypi.org/project/linkml/) |
| `linkml-runtime` | `packages/linkml_runtime/src/linkml_runtime/` | `tests/linkml_runtime/` | [linkml-runtime](https://pypi.org/project/linkml-runtime/) |

Use `uv run` for Python and other project commands (e.g., `uv run python`).

## Testing

Use Makefile targets (✅) instead of ad-hoc pytest commands. CI mirrors these targets for local-CI symmetry.

| Target | Scope | Example with custom path |
|---|---|---|
| `make test-linkml` | Fast tests for `linkml` package | `make test-linkml TEST_PATH=tests/linkml/test_compliance/` |
| `make test-linkml-runtime` | Fast tests for `linkml-runtime` package | `make test-linkml-runtime TEST_PATH=tests/linkml_runtime/test_foo.py` |
| `make test` | Both fast targets (linkml + runtime) | — |
| `make test-slow` | Slow-marked linkml tests only | `make test-slow TEST_PATH=tests/linkml/test_biolink/` |
| `make test-all` | Both fast targets + slow linkml tests | — |
| `make test-branch` | Auto-detect changed package(s) and run their fast tests | — |

**Flags** — append via `PYTEST_FLAGS`:
- `make test PYTEST_FLAGS="-n auto"` — parallel execution; may saturate available CPUs
- `make test PYTEST_FLAGS="-x --tb=short"` — stop on first failure, short traceback
- `make test COVERAGE=true` — accumulate serial coverage.py runs

Local LinkML targets exclude notebooks because they modify the shared venv.
CI keeps notebooks out of the fast job, includes them in slow test collection,
and runs them in a dedicated job. These targets exclude kroki.
Network-marked tests use local stubs by default; opt into live requests with `PYTEST_FLAGS="--with-network"`.
`COVERAGE=true` appends to existing coverage data: run `uv run coverage erase` first for a fresh report.
Do not combine it with xdist (`-n`) or parallel make; use pytest-cov (`PYTEST_FLAGS="-n auto --cov"`) for xdist instead.

### Workflow

1. **Run `make test-branch`** — auto-detects committed package changes vs `main` and runs their fast tests (it does not inspect uncommitted changes). Set `BASE_BRANCH=origin/main` if needed. For optional parallel execution, see the [contributor guide](docs/maintainers/contributing.md).
2. **If tests fail**, run only the failing tests:
   `make test-linkml TEST_PATH=<path> PYTEST_FLAGS="-x --tb=short"`
3. **Once failing tests pass**, re-run the full fast suite for the affected package(s):
   `make test-linkml` (and/or `make test-linkml-runtime`)
4. **When fast tests are green**, run slow tests:
   `make test-slow`

## Best Practices

* Read `.github/workflows/main.yaml` when something doesn't work locally - CI often has workarounds or uses external services that explain expected behavior.
* Use `uv run` - Always prefix commands with `uv run` to ensure the correct environment.
* Use doctests liberally—these serve as both explanatory examples for humans and as unit tests
* For longer examples, write pytest tests
* always write pytest functional style rather than unittest OO style
* use modern pytest idioms, including `@pytest.mark.parametrize` to test for combinations of inputs
* NEVER write mock tests unless requested. I need to rely on tests to know if something breaks
* For tests that have external dependencies, you can do `@pytest.mark.integration`
* Do not "fix" issues by changing or weakening test conditions. Try harder, or ask questions if a test fails.
* Avoid try/except blocks, these can mask bugs
* Failing fast is a good principle
* Optional dependencies are the documented exception to the two rules above. Guard the import, not the spec: `try: import x` / `except ImportError as exc: raise ImportError("x is required. Install with: pip install 'linkml[extra]'") from exc` - see `generators/bigquerygen.py`. `importlib.util.find_spec` raises under the test fixture below, which hides your message.
* Testing that an optional dependency is absent is not a mock test: use the `mock_missing_import` fixture in `tests/conftest.py`. Do not build isolated environments in CI for this.
* Follow the DRY principle
* Avoid repeating chunks of code, but also avoid premature over-abstraction
* Declarative principles are favored
* Always use type hints, always document methods and classes
* always use pytest, never unittest
