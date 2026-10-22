"""Schemas base compartilhados da API (envelope de resposta padrao)."""
from typing import Optional
from uuid import uuid4
from pydantic import BaseModel, ConfigDict
from utils.exceptions.common_exceptions import BaseApiException

def to_camel(string: str) -> str:
    parts = string.split("_")
    return parts[0] + "".join(word.capitalize() for word in parts[1:])

class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True
    )

class ResultData(ApiModel):
    """Metadata of a response, and the whole of an error response.

    Every refusal of the API is read from here: the HTTP code, the English
    sentence, the id the logs can be searched by, and — when the refusal has
    more than one shape — the stable identifier of the broken rule with the
    numbers behind it.
    """

    code: int
    description: str
    response_id: str
    # Stable identifier of the rule that was broken, next to the prose that
    # explains it. The API answers in English and the screens are in
    # Portuguese, so without it a client would have to match on `description`
    # to decide what to write, and the next rewording of a sentence would
    # break the screen without touching a single contract.
    #
    # Null wherever the status code is the whole answer, and dropped from the
    # payload when it is: see the handlers in main.
    reason: Optional[str] = None
    # Whatever the screen needs to write its own sentence: how many players
    # are missing, which ones, and which other rules failed in the same call.
    # It is free-form on purpose — one shape per reason, documented where the
    # reason is raised — and camelCase inside, like every other payload.
    details: Optional[dict] = None

    @classmethod
    def from_code(cls, code: int, description: str, response_id: Optional[str] = None):
        return cls(
            code=code,
            description=description,
            response_id=response_id or str(uuid4()),
        )

class BaseResponse(ApiModel):
    """Envelope padrao de resposta da API, com metadados em result_data."""
    result_data: ResultData

    @classmethod
    def ok(cls, description: str = "Success"):
        return cls(result_data=ResultData.from_code(200, description))

    @classmethod
    def from_exception(cls, exc: BaseApiException):
        result_data = ResultData.from_code(
            exc.status_code,
            exc.error_message or "Unexpected error"
        )
        # The identifier and the numbers ride inside result_data, next to the
        # code and the description, instead of in an envelope of their own:
        # every client already reads this object to find out what went wrong.
        result_data.reason = exc.reason
        result_data.details = exc.details

        return cls(result_data=result_data)

    @classmethod
    def from_code(cls, code: int, description: str):
        return cls(result_data=ResultData.from_code(code, description))
