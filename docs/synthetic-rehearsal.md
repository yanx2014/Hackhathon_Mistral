# AgentWatch E2E rehearsal — SYNTHETIC ONLY

No ClickHouse, worker process or production Langfuse credentials are used.
The run never labels the fixture as Langfuse data and never uses `--for-b`.
The native dashboard is exercised with real Streamlit widget clicks in two
independent temporary SQLite stores. The dashboard decision is **simulated**.
It must not be presented as an execution against D's worker. A requested hosted
Large 4 recommendation is recorded separately, never auto-approved.

## Run

From the repository root in Python 3.11 or 3.12:

```sh
python -m pip install -r requirements.txt -r requirements-agentwatch.txt
python rehearsal_synthetic.py
```

Install a supported native Torch wheel first (CPU wheel on Linux). This command
runs the pinned Timestral model, produces 10 P10/P50/P90 values on 60 one-minute
toy observations (58 known), builds B's nine-field projection, and exercises
both approve and reject in the dashboard. It prints a private temporary report
path containing the full JSON and observed control-state changes. A Timestral
error exits nonzero; there is no heuristic replacement.

### Mac fallback for Hugging Face Xet/CAS errors

Direct pinned HTTPS downloads were verified with stock curl, without the Xet CAS
client. The script checks published SHA-256 hashes before updating the snapshot.

```sh
export HF_HOME="$HOME/.cache/agentwatch-timestral"
sh scripts/cache_timestral_rehearsal.sh "$HF_HOME"
export HF_HUB_DISABLE_XET=1 HF_HUB_OFFLINE=1 TIMESTRAL_LOCAL_FILES_ONLY=1
python rehearsal_synthetic.py
```

If the snapshot is already cached, verify it without downloading or modifying
anything and run the local CPU smoke with all providers disabled:

```sh
. .venv/bin/activate
export HF_HOME="$HOME/.cache/agentwatch-timestral"
PYTHON="$VIRTUAL_ENV/bin/python" sh scripts/cache_timestral_rehearsal.sh "$HF_HOME" --verify-only &&
  HF_HUB_DISABLE_XET=1 HF_HUB_OFFLINE=1 TIMESTRAL_LOCAL_FILES_ONLY=1 python rehearsal_synthetic.py
```

Use the same `HF_HOME` that was populated during installation. A successful smoke
prints `timestral: actual_local_inference` and two simulated dashboard outcomes:
`REJECTED` stays at V2; `EXECUTED` switches temporary SQLite to V1. No hosted
model, Langfuse, ClickHouse or worker calls are made.

If you cannot install Torch or fetch the weights on the demo machine, add
`--recorded-timestral` explicitly. This uses the checked-in
[`examples/agentwatch-e2e.synthetic.json`](../examples/agentwatch-e2e.synthetic.json)
recording from actual pinned Timestral CPU inference. It is not a new inference.

## One hosted Large 4 call without Langfuse

With `MISTRAL_API_KEY` already exported locally, run:

```sh
python rehearsal_synthetic.py --large4-no-langfuse
```

This reuses the recorded pinned Timestral result, skips the dashboard and
local inference, and uses no Langfuse, ClickHouse or SQLite. Part B validates
the response. It sends at most one POST (2,048 max output tokens), with no retry,
redirect or fallback. A successful response is labelled
**SYNTHETIC INPUT / REAL LARGE 4 INFERENCE**. The private local report includes
the recommendation; nothing is registered or approved. No trace is produced.
If the API reports a length stop or uses all 2,048 completion tokens,
the command returns `incomplete_generation` without decoding or saving a
recommendation. The report includes the sanitized `finish_reason` and usage,
never the partial text. Do not rerun after an ambiguous timeout without checking usage.

## Optional one hosted Large 4 call and Langfuse trace

Set these variables in the local environment, without copying values to chat,
command arguments or files that are committed:

- `MISTRAL_API_KEY`: existing hackathon API credential.
- `AGENTWATCH_REHEARSAL_LANGFUSE_PUBLIC_KEY` and
  `AGENTWATCH_REHEARSAL_LANGFUSE_SECRET_KEY`: keys of an already authorized,
  **separate** rehearsal project not read by live Part A.
- `AGENTWATCH_REHEARSAL_LANGFUSE_BASE_URL`: that project's official regional
  Cloud URL (EU, US, or JP). Do not use D's worker project or alias its keys.

Run `python rehearsal_synthetic.py --large4`. If local Timestral is blocked,
`python rehearsal_synthetic.py --recorded-timestral --large4` still calls
Large 4 with the authentic recorded synthetic forecast. The invocation sends
at most **one POST**, with 2,048 max output tokens, no redirects and no retries.
The trace is marked SYNTHETIC, tagged supervisor and read back by trace ID.
The report only marks a validated model recommendation and confirmed readback
when both steps occur. Missing credentials fail closed after the local proof.
A timeout or HTTP failure can consume the single attempt. Do not retry blindly;
check with the team before initiating another billable attempt.

For an interactive **simulated** dashboard walkthrough, use
`AGENTWATCH_FORCE_SAMPLE=1 python -m streamlit run src/dashboard/app.py`
and select **demo: full story**. That standalone UI uses its own existing
illustrative fixture; the E2E command above injects the actual Timestral
synthetic forecast and its minute history into the dashboard smoke test.
