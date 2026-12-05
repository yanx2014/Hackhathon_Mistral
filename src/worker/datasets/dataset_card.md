# AgentWatch reviewed support examples

Use approved version directories for internal evaluation or separately authorized training. Each example includes a question, final reviewed answer, citation, policy snapshot digest, worker model, prompt version, run ID and dataset decision.

The worker uses ten fictional support policies. Its sample tickets overlap with mock lookup fixtures. Accuracy on these examples measures regression coverage. Reviewers should check relevance, policy grounding, edited answers and privacy before admission. Pattern-based redaction can miss identifiers expressed in unexpected ways.

Run `python export_training_candidates.py` from the project directory, inspect an individual file under `datasets/candidates/`, then pass `--decision approve` or `--decision reject` with `--run-id`, `--reviewer` and `--version`. Only the explicit dataset approval writes the versioned example. Rejection retains decision metadata. Runtime directories are created on first use.

The project specifies no redistribution license for ticket data. Confirm source rights and consent before sharing an approved dataset. Automatic support replies alone are ineligible. A validated turn with positive feedback or an eligible historical human review can become a candidate. Dataset admission requires a separate reviewer decision.
