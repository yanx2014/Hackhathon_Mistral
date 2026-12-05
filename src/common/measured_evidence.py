"""Read the same operator-supplied V1/V2 measurements for the CLI and dashboard."""
from math import isclose
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import PromptEval


class VersionMeasurement(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    sample_size: int = Field(gt=0)
    accuracy: float = Field(ge=0, le=1)
    avg_cost_usd: Annotated[float, Field(ge=0)] | None


class MeasuredEvidence(BaseModel):
    source: Literal["measured_worker_evaluation"]
    versions: dict[Literal["V1", "V2"], VersionMeasurement]

    def prompt_evals(self) -> list[PromptEval]:
        if set(self.versions) != {"V1", "V2"}:
            raise ValueError("Measured evaluations must include both V1 and V2")
        evaluations = []
        for version, measurement in sorted(self.versions.items()):
            successes = measurement.accuracy * measurement.sample_size
            correct = round(successes)
            if not isclose(successes, correct, rel_tol=0, abs_tol=1e-8):
                raise ValueError("Accuracy must correspond to an observed number of correct tickets")
            evaluations.append(PromptEval(prompt_version=version, tickets=measurement.sample_size,
                                          correct=correct, avg_cost_usd=measurement.avg_cost_usd))
        return evaluations
