"""Text-only questions and bounded results shared by the Hub and companion."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Provider = Literal["typesafe", "openrouter"]
QuestionName = Annotated[
    str, StringConstraints(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_-]+$")
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Instructions = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
StateText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
ModelName = Annotated[
    str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9./_-]+$")
]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoulCriteria(Contract):
    true: ShortText | None = None
    false: ShortText | None = None


class NoulQuestion(Contract):
    type: Literal["noul"]
    instructions: Instructions
    criteria: NoulCriteria | None = None


class ChoiceQuestion(Contract):
    type: Literal["choice"]
    instructions: Instructions
    criteria: Annotated[dict[QuestionName, ShortText], Field(min_length=2, max_length=8)]


class ScoreQuestion(Contract):
    type: Literal["score"]
    instructions: Instructions
    criteria: Annotated[list[ShortText], Field(min_length=2, max_length=8)]


Question = Annotated[NoulQuestion | ChoiceQuestion | ScoreQuestion, Field(discriminator="type")]
Questions = Annotated[dict[QuestionName, Question], Field(min_length=1, max_length=8)]


class DecisionInput(Contract):
    model: ModelName | None = None
    state: StateText
    questions: Questions


class NoulAnswer(Contract):
    type: Literal["noul"]
    noul: Probability


class ChoiceAnswer(Contract):
    type: Literal["choice"]
    choice: QuestionName
    confidence: Probability
    probabilities: Annotated[dict[QuestionName, Probability], Field(min_length=2, max_length=8)]


class ScoreAnswer(Contract):
    type: Literal["score"]
    score: Annotated[float, Field(ge=0, le=7, allow_inf_nan=False)]
    confidence: Probability
    legend: Annotated[dict[QuestionName, ShortText], Field(min_length=2, max_length=8)]
    probabilities: Annotated[dict[QuestionName, Probability], Field(min_length=2, max_length=8)]


Answer = Annotated[NoulAnswer | ChoiceAnswer | ScoreAnswer, Field(discriminator="type")]
Answers = Annotated[dict[QuestionName, Answer], Field(max_length=8)]


class Usage(Contract):
    input_tokens: Annotated[int, Field(ge=0, le=10_000_000)]
    output_tokens: Annotated[int, Field(ge=0, le=10_000_000)]
    estimated_usd: Annotated[float, Field(ge=0, le=1_000, allow_inf_nan=False)] | None = None
    provider_reported_usd: Annotated[float, Field(ge=0, le=1_000, allow_inf_nan=False)] | None = None


class DecisionResult(Contract):
    status: Literal["ok", "abstain", "unavailable", "error"]
    reason: Annotated[str, StringConstraints(max_length=1000)] | None = None
    error_code: QuestionName | None = None
    provider: Provider | None = None
    model: ModelName | None = None
    answers: Answers | None = None
    usage: Usage | None = None
    latency_ms: Annotated[float, Field(ge=0, le=300_000, allow_inf_nan=False)] | None = None
    cache_hit: bool = False
    provider_request: bool = False
    uncertain: bool = False
    request_count: Annotated[int, Field(ge=0, le=3)] | None = None
    retry_count: Annotated[int, Field(ge=0, le=2)] | None = None
    pricing_date: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")] | None = None

    @model_validator(mode="after")
    def valid_result(self):
        if self.status == "ok" and (not self.answers or self.uncertain):
            raise ValueError("An ok result requires validated answers and definite execution")
        if self.status != "ok" and not self.reason:
            raise ValueError("A non-ok result needs a reason")
        if self.uncertain and self.cache_hit:
            raise ValueError("An uncertain attempt cannot be a cache hit")
        return self

    def check_answers(self, request: DecisionInput):
        if self.answers is None:
            return
        if (self.status == "ok" and self.answers.keys() != request.questions.keys()) or (
            not self.answers.keys() <= request.questions.keys()
        ):
            raise ValueError("Decision answer names do not match the request")
        for name, answer in self.answers.items():
            question = request.questions[name]
            if answer.type != question.type:
                raise ValueError("Decision answer type does not match the request")
            if isinstance(answer, ChoiceAnswer):
                if (
                    answer.probabilities.keys() != question.criteria.keys()
                    or answer.choice not in question.criteria
                ):
                    raise ValueError("Choice answer options do not match the request")
            elif isinstance(answer, ScoreAnswer):
                legend = {str(index): label for index, label in enumerate(question.criteria)}
                if (
                    answer.legend != legend
                    or answer.probabilities.keys() != legend.keys()
                    or answer.score > len(legend) - 1
                ):
                    raise ValueError("Score answer scale does not match the request")
            else:
                continue
            if abs(sum(answer.probabilities.values()) - 1) > 0.015:
                raise ValueError("Decision probabilities do not sum to one")
