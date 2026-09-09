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
    code: int
    description: str
    response_id: str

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
        return cls(
            result_data=ResultData.from_code(
                exc.status_code,
                exc.error_message or "Unexpected error"
            )
        )

    @classmethod
    def from_code(cls, code: int, description: str):
        return cls(result_data=ResultData.from_code(code, description))
