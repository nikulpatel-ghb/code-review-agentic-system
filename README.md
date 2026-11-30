# N-Code Review Agentic System

Local, read-only review of a pinned public GitHub repository snapshot. Three specialists find candidate bugs, security-sensitive patterns and missing regression tests. Findings retain source links, scope limits and uncertainty for human review.

Start with [Submission_Code_Review_Agent.ipynb](./notebooks/Submission_Code_Review_Agent.ipynb) for implementation status and evidence. Use [Code_Review_Agent_Project_Playbook.ipynb](./notebooks/Code_Review_Agent_Project_Playbook.ipynb) for setup, design, operating procedures and the evaluation plan.

## Run on Windows

Verified environment: CPython 3.14.8, Streamlit 1.67.0. The lock file is a snapshot of this Windows environment; other Python/OS combinations have not been certified.

```powershell
uv venv --python 3.14 .venv-integrations
uv pip install --python .venv-integrations/Scripts/python.exe -r requirements.lock.txt
Copy-Item .env.example .env
.\launch_app.ps1
```

Copy the environment template only on a new checkout; preserve an existing local configuration. The launcher uses `app.py`, which serves the UI and report download routes. Open http://localhost:8765. Start with integrations OFF for deterministic review. Public GitHub reads work without a token, subject to API limits.

## Optional integrations

Configure secrets locally and restart before enabling switches in Advanced settings:

| Integration | Configuration | Current validation |
|---|---|---|
| LangChain via Langfuse | `LANGFUSE_GATEWAY_KEY`, exact `REVIEW_MODEL_NAME`, provider/base URL/Responses settings in template | Live structured connectivity passed; repository-review quality not measured |
| LangGraph | No cloud key; local SQLite checkpoints | Graph execution, approval restore/resume and replay tested |
| Mem0 hosted | `MEM0_API_KEY`, stable `REVIEW_USER_ID` | Authentication and request acceptance passed; writes returned PENDING and durable retrieval remains unverified |

LangChain sends bounded Python source to the configured model and consumes provider credits. Mem0 receives only explicit feedback and review metadata after a decision. A queued Mem0 response is recorded as `memory.queued`. Preferences affect model review when LangChain is ON. The local reviewer ID is not authentication for a shared deployment.

## Verify

```powershell
.venv-integrations/Scripts/python.exe -m pytest -q
.venv-integrations/Scripts/python.exe -m mypy src --ignore-missing-imports
```

The local suite contains 56 tests. Notebook code uses synthetic/mocked inputs; hosted validation is separately described in the submission notebook. The included sample workbook is synthetic export evidence, not a scored public-repository review.

## Submission contents and limits

The package includes source, tests, dependencies, both notebooks, architecture reference, a sample workbook and this guide. Credentials, environments, checkpoints, caches and private runtime files are excluded. Rebuild with `python scripts/build_submission.py` using the prepared environment.

This is a runnable implementation package. Three-sample human quality evaluation, comparative scores, demo video, Google Doc/reviewer links and final cohort upload remain outstanding. No measured accuracy or completed submission is claimed. The architecture SVG shows the current UI, workflow, API calls and validation status.

Downloaded Excel reports contain two formatted worksheets with filters, frozen headers and source links. They intentionally do not use structured Excel tables. Re-download or restore a review to regenerate an older report after upgrading.

Model requests have a 60-second caller deadline with no SDK retries, and sequential specialists share a 180-second model-phase budget. Timeouts produce partial reports. Live elapsed timers use server monotonic samples only; polling does not recreate the dashboard DOM. The submission ZIP was removed at the user's request and has not been rebuilt.
