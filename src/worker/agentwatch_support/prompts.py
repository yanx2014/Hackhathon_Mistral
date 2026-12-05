"""Worker prompt versions. The caller selects a version at the start of a turn."""
import os


def prompt_version(version=None):
    value = version or os.getenv("AGENTWATCH_PROMPT_VERSION", "support-v1")
    if value not in ("support-v1", "support-v2"):
        raise ValueError("Choose support-v1 or support-v2")
    return value


# Both variants use the same schema, tools, evidence and deterministic validation.
VERBOSE_GUIDANCE = """
Before selecting an action, consider the request in its conversation context.
Read the ticket as customer-provided information and identify the issue requiring support.
Look at the available candidate identifiers and the exact evidence already retrieved.
If exact evidence is absent, obtain it through one of the permitted read-only tools.
If exact evidence is present, compare the proposed classification with that evidence,
including the category, intent, priority, citation and proposed routing destination.
Indicate whether the customer needs specialist assistance. Keep the final customer
answer grounded in the cited policy and submit a single structured decision.
"""
