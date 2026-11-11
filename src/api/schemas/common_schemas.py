"""Schemas base compartilhados da API (envelope de resposta padrao)."""
import unicodedata
from typing import Optional
from uuid import uuid4
from pydantic import AfterValidator, BaseModel, ConfigDict
from pydantic_core import PydanticCustomError
from application.domain.models.player_customization import MIN_NAME_LENGTH
from application.domain.moderation.invisible_characters import (
    has_hidden_character,
    has_hidden_text_character,
)
from application.domain.moderation.offensive_names import (
    find_offense,
    find_offense_in_text,
    grows_in_nfkd,
    locate_offense,
)
from utils.exceptions.common_exceptions import BaseApiException

# A public name needs a letter or a number: a name of "!!!!!" or of sixty blessings is a name that
# prints as a mark. Decision of the owner, easy to take back: set it to True and a name made of
# emoji (a symbol, category So) is taken as well.
EMOJI_ONLY_NAMES_ALLOWED = False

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
        raise PydanticCustomError("offensive_name", "O nome tem uma palavra ofensiva.")

    return value

def refuse_offensive_text(value: str) -> str:
    """Refuse a public text (a description, an address, a bio, a note) that carries a swear word
    or a term of hate.

    The same refusal as a name, with the same `type`; the `loc` of the error says which field
    it was, and the `ctx` says where in the text (`excerpt`, `end`) when that is found in time.
    A tab and a line break stay allowed: a description has paragraphs. The numbers that are a code
    ("1488") do not count: they are a street number or a price.

    Args:
        value (str): the text
    Returns:
        str: the same text
    Raises:
        PydanticCustomError: `offensive_name`, when the text has an offensive term
    """
    if find_offense_in_text(value):
        raise PydanticCustomError(
            "offensive_name", "O texto tem uma palavra ofensiva.", locate_offense(value) or {}
        )

    return value


def refuse_hidden_text(value: str) -> str:
    """Refuse a long text with a control that is not a tab or a line break, a lone surrogate, a
    noncharacter or a bidi that embeds, overrides or isolates: a NUL is an error of the database
    and the others bend the lists the text is printed in.

    Args:
        value (str): the text
    Returns:
        str: the same text
    Raises:
        PydanticCustomError: `hidden_characters`
    """
    if has_hidden_text_character(value):
        raise hidden_characters_error()

    return value


def refuse_public_text(value: str) -> str:
    """Everything a public text is held to besides its size: the swear word first, then the
    character that cannot be there.

    Args:
        value (str): the text
    Returns:
        str: the same text
    """
    return refuse_hidden_text(refuse_offensive_text(value))


def hidden_characters_error() -> PydanticCustomError:
    """The 422 of a text with a tab, a line break, a control or an invisible character.

    The screens choose the sentence by the `type`, never by the text.
    """
    return PydanticCustomError(
        "hidden_characters",
        "O texto tem tab, quebra de linha, caractere de controle ou invisível.",
    )


def no_visible_letter_error() -> PydanticCustomError:
    """The 422 of a name without a letter or a number, or with fewer visible characters than the
    minimum; the minimum is in the `ctx` (`min_visible`) for the screen to write it."""
    return PydanticCustomError(
        "no_visible_letter",
        "O nome precisa de ao menos {min_visible} caracteres e de uma letra ou número.",
        {"min_visible": MIN_NAME_LENGTH},
    )


def refuse_hidden_name(value: str) -> str:
    """Refuse a name with a tab, a line break, a control, an invisible or a text-direction
    character: it is printed in the rankings and in the lists, and a name that flips the text
    around it, or that is cut in two lines, hurts whoever reads them.

    Args:
        value (str): the name
    Returns:
        str: the same name
    Raises:
        PydanticCustomError: `hidden_characters`, when the name has one
    """
    if has_hidden_character(value):
        raise hidden_characters_error()

    return value


def has_letter_or_number(value: str) -> bool:
    """Whether a text has a letter or a number (and, if `EMOJI_ONLY_NAMES_ALLOWED`, an emoji).

    A ligature that NFKD spreads into many letters (U+FDFA, the blessing after a name, is a
    letter of its own and becomes 18) is a mark here, not a letter: sixty of them are no name.
    """
    wanted = ("L", "N", "So") if EMOJI_ONLY_NAMES_ALLOWED else ("L", "N")

    return any(
        unicodedata.category(char).startswith(wanted) and not grows_in_nfkd(char)
        for char in value
    )


def refuse_name_without_letter(value: str) -> str:
    """Refuse a name that has no letter and no number in it ("!!!!!", sixty blessings).

    Args:
        value (str): the name
    Returns:
        str: the same name
    Raises:
        PydanticCustomError: `no_visible_letter`, the same one as a name with too few visible
            characters
    """
    if not has_letter_or_number(value):
        raise no_visible_letter_error()

    return value


def refuse_public_name(value: str) -> str:
    """Everything a public name is held to besides its size: the swear word first (so the sentence
    of a swear word hidden by a line separator is the swear word), then the invisible character,
    then the name with no letter.

    Args:
        value (str): the name
    Returns:
        str: the same name
    """
    return refuse_name_without_letter(refuse_hidden_name(refuse_offensive_name(value)))


# Put it in the Annotated of every field that holds a public name.
PUBLIC_NAME = AfterValidator(refuse_public_name)
# And this one in the Annotated of every free text that other users read.
PUBLIC_TEXT = AfterValidator(refuse_public_text)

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
