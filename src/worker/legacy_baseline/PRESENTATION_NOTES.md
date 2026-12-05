# Person D presentation notes

## Evidence to collect

- Screenshot or direct link to one V1 Langfuse trace.
- Screenshot or direct link to one V2 Langfuse trace.
- V1 versus V2 input tokens, total tokens, median latency and accuracy.
- One clear statement of the controlled workload and its limitations.

## Opening script

"An AI agent can still return correct answers while a prompt change silently
increases every request's token cost. AgentWatch observes those runs, forecasts
whether spending will cross a budget, recommends a tested rollback and waits
for a human before applying it."

## Demo handoff

"These are real worker-agent traces from the event. The workload and ticket set
are fixed, so the two prompt versions are compared under the same conditions."

## Results script template

"On [N] identical ticket runs, the shorter V1 prompt used [X] fewer input tokens
than V2. Accuracy was [A] for V1 and [B] for V2. Median latency changed from [L2]
to [L1]. These are prototype results from a controlled workload, not a production
guarantee."

## Honest limitation

"Our trace history is small and deliberately generated during the hackathon.
The forecast is conditional on the workload continuing, so the next step is to
validate it over longer, naturally changing production traffic."
