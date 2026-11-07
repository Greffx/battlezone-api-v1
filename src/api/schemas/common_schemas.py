"""Schemas base compartilhados da API (envelope de resposta padrao)."""
from typing import Optional
from uuid import uuid4
from pydantic import AfterValidator, BaseModel, ConfigDict
from pydantic_core import PydanticCustomError
from application.domain.moderation.offensive_names import find_offense
from utils.exceptions.common_exceptions import BaseApiException

def refuse_offensive_name(value: str) -> str:
    """Refuse a public name that carries a swear word or a term of hate.

    The refusal is a 422 whose `type` is `offensive_name`: the screens recognize it by the
    type, never by the sentence.

    Args:
        value (str): the name
    Returns:
        str: the same name
    Raises:
        PydanticCustomError: `offensive_name`, when the name has an offensive term
    """
    if find_offense(value):
        raise PydanticCustomError("offensive_name", "The name has an offensive word.")

    return value

# Put it in the Annotated of every field that holds a public name.
NO_OFFENSIVE_TERMS = AfterValidator(refuse_offensive_name)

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
    def from_code(cls, code: int, description: str):
        return cls(
            code=code,
            description=description,
            response_id=str(uuid4()),
        )

class BaseResponse(ApiModel):
    """Envelope padrao de resposta da API, com metadados em result_data."""
    result_data: ResultData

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
