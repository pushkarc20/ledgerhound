# GENERATED from docs/openapi.json by `uv run datamodel-codegen`. Do not edit by hand.

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel


class Model(RootModel[str]):
    root: Annotated[
        str,
        Field(
            description='Defaults: claude-haiku-5-5 (cloud), qwen3:4b-instruct (local).',
            max_length=100,
            title='Model',
        ),
    ]


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    question: Annotated[str, Field(max_length=2000, min_length=1, title='Question')]
    mode: Annotated[
        Literal['local', 'cloud'] | None,
        Field(description='Defaults to LEDGERHOUND_MODE, else cloud.', title='Mode'),
    ] = None
    model: Annotated[
        Model | None,
        Field(
            description='Defaults: claude-haiku-5-5 (cloud), qwen3:4b-instruct (local).',
            title='Model',
        ),
    ] = None
    max_steps: Annotated[int | None, Field(ge=1, le=12, title='Max Steps')] = 8


class BodyUploadV1DatasetsUploadPost(BaseModel):
    file: Annotated[
        bytes,
        Field(
            json_schema_extra={'contentMediaType': 'application/octet-stream'},
            title='File',
        ),
    ]


class DatasetInfo(BaseModel):
    dataset_id: Annotated[str, Field(title='Dataset Id')]
    synthetic: Annotated[bool, Field(title='Synthetic')]
    transaction_count: Annotated[int, Field(title='Transaction Count')]
    first_date: Annotated[str | None, Field(title='First Date')]
    last_date: Annotated[str | None, Field(title='Last Date')]
    months: Annotated[list[str], Field(title='Months')]
    finding_counts: Annotated[dict[str, int], Field(title='Finding Counts')]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    decision: Annotated[
        Literal['approved_for_copy', 'rejected'], Field(title='Decision')
    ]


class DraftView(BaseModel):
    draft_id: Annotated[str, Field(title='Draft Id')]
    finding_id: Annotated[str, Field(title='Finding Id')]
    message_type: Annotated[str, Field(title='Message Type')]
    status: Annotated[str, Field(title='Status')]
    to: Annotated[str, Field(title='To')]
    subject: Annotated[str, Field(title='Subject')]
    body: Annotated[str, Field(title='Body')]
    decided_by: Annotated[str | None, Field(title='Decided By')]
    decided_at: Annotated[str | None, Field(title='Decided At')]


class ErrorBody(BaseModel):
    code: Annotated[str, Field(title='Code')]
    message: Annotated[str, Field(title='Message')]


class ErrorResponse(BaseModel):
    error: ErrorBody


class FindingView(BaseModel):
    finding_id: Annotated[str, Field(title='Finding Id')]
    kind: Annotated[
        Literal['recurring', 'price_increase', 'duplicate', 'spike', 'suspicious_text'],
        Field(title='Kind'),
    ]
    merchant: Annotated[str, Field(title='Merchant')]
    txn_ids: Annotated[list[str], Field(title='Txn Ids')]
    details: Annotated[
        dict[str, Any],
        Field(
            description='Code-computed numbers and evidence. Keys depend on the kind.',
            title='Details',
        ),
    ]


class FindingsResponse(BaseModel):
    count: Annotated[int, Field(title='Count')]
    findings: Annotated[list[FindingView], Field(title='Findings')]


class Health(BaseModel):
    status: Annotated[Literal['ok'], Field(title='Status')]
    version: Annotated[str, Field(title='Version')]
    local_only: Annotated[bool | None, Field(title='Local Only')] = True


class PolicyView(BaseModel):
    passed: Annotated[bool, Field(title='Passed')]
    summary: Annotated[str, Field(title='Summary')]
    numbers_checked: Annotated[int, Field(title='Numbers Checked')]
    ungrounded_numbers: Annotated[list[str], Field(title='Ungrounded Numbers')]
    advice_phrases: Annotated[list[str], Field(title='Advice Phrases')]
    action_claims: Annotated[list[str], Field(title='Action Claims')]
    false_draft_claims: Annotated[
        list[str] | None,
        Field(
            description='Says a draft was made, but this run created none.',
            title='False Draft Claims',
        ),
    ] = None
    has_disclaimer: Annotated[bool, Field(title='Has Disclaimer')]


class SampleRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    seed: Annotated[
        int | None,
        Field(description='Same seed, same data.', ge=0, le=1000000, title='Seed'),
    ] = 42
    months: Annotated[int | None, Field(ge=4, le=24, title='Months')] = 6
    holdout: Annotated[
        bool | None,
        Field(
            description='Use merchants the categorization rules have never seen.',
            title='Holdout',
        ),
    ] = False


class ToolCallView(BaseModel):
    step: Annotated[int, Field(title='Step')]
    tool: Annotated[str, Field(title='Tool')]
    ok: Annotated[bool, Field(title='Ok')]
    error_code: Annotated[str | None, Field(title='Error Code')]


class ToolResponse(BaseModel):
    ok: Annotated[bool, Field(title='Ok')]
    data: Annotated[dict[str, Any], Field(title='Data')]


class AgentRunResponse(BaseModel):
    mode: Annotated[str, Field(title='Mode')]
    model: Annotated[str, Field(title='Model')]
    answer: Annotated[str, Field(title='Answer')]
    stop_reason: Annotated[str, Field(title='Stop Reason')]
    steps: Annotated[int, Field(title='Steps')]
    tool_calls: Annotated[list[ToolCallView], Field(title='Tool Calls')]
    input_tokens: Annotated[int, Field(title='Input Tokens')]
    output_tokens: Annotated[int, Field(title='Output Tokens')]
    cost_usd: Annotated[str | None, Field(title='Cost Usd')]
    latency_ms: Annotated[int, Field(title='Latency Ms')]
    policy: PolicyView
    drafts_created: Annotated[list[DraftView], Field(title='Drafts Created')]
