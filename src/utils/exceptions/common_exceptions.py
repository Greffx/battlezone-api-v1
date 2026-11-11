"""
@module: exceptions class
"""

from http import HTTPStatus
from typing import Optional


class CommonException(Exception):
    """
    Config Exception
    """

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class RepositoryException(CommonException):
    """
    Repository Exception
    """

class DuplicateRecordException(RepositoryException):
    """
    Duplicate Record Exception, raised when a write breaks a unique constraint
    """

class ProcessingError(CommonException):
    """Processing Error"""

class BaseApiException(Exception):
    """
    Base Api Exception for general exceptions

    `reason` and `details` are what makes a refusal usable by a screen. The
    message is English prose, and the screens are in Portuguese: a client that
    had to tell one 409 from another would be matching on that prose, and the
    next rewording of a sentence would silently break it. `reason` is the
    stable identifier of the rule that was broken, and `details` carries the
    numbers and the names the screen needs to write its own sentence.

    Both are optional, because most refusals have a single cause the status
    code already names.
    """

    def __init__(
        self,
        error_message: str,
        status_code: int,
        reason: Optional[str] = None,
        details: Optional[dict] = None,
    ):
        super().__init__(error_message)
        self.error_message = error_message
        self.status_code = status_code
        self.reason = reason
        self.details = details

class InvalidEmailException(BaseApiException):
    """
    InvalidEmailException class

    The signup of an e-mail that is taken gives it a `reason` (`email_in_use`), so that the
    screen puts the sentence on the field and not only on a toast; the links that are invalid or
    expired do not carry one.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST, reason=reason)

class UserException(BaseApiException):
    """
    UserException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class CaptchaException(BaseApiException):
    """
    CaptchaException class, raised when the captcha is missing or refused
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class UnauthorizedException(BaseApiException):
    """
    UnauthorizedException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.UNAUTHORIZED)

class ForbiddenException(BaseApiException):
    """
    ForbiddenException class

    `reason` is for the 403 a screen acts on, such as the plan that expired.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN, reason)


class SubscriptionInactiveException(ForbiddenException):
    """
    Raised wherever a plan that cannot be used blocks an action

    One reason for every block, so the screen acts on it once; the sentence says
    what to do in each state of the plan: pay it, renew it or choose one. The
    messages are Portuguese on purpose: they are shown to the organizer as they are.
    """

    MESSAGES = {
        "pending": "Seu plano ainda não foi pago. Pague para criar e editar torneios e lojas.",
        "none": "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas.",
    }
    EXPIRED_MESSAGE = "Seu plano venceu. Renove para criar e editar torneios e lojas."

    def __init__(self, state: str = "expired"):
        super().__init__(
            self.MESSAGES.get(state, self.EXPIRED_MESSAGE), reason="subscription_inactive"
        )

class EmailNotVerifiedException(BaseApiException):
    """
    EmailNotVerifiedException class, raised when the credentials are right
    but the account email was not confirmed yet
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN)

class NotFoundException(BaseApiException):
    """
    NotFoundException class

    `reason` tells apart the one 404 a screen acts on — a decklist that exists
    but was not sent — from the plain "no such record".
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.NOT_FOUND, reason)

class ConflictException(BaseApiException):
    """
    ConflictException class

    The one refusal that carries a `reason` today: a conflict is the API
    saying "the thing you asked for does not fit the state this record is
    in", and there are as many of those per endpoint as there are rules.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
        details: Optional[dict] = None,
    ):
        super().__init__(error_message, HTTPStatus.CONFLICT, reason, details)

class PlanLimitException(BaseApiException):
    """
    PlanLimitException class, raised when the plan does not allow the operation
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN)

class SubscriptionException(BaseApiException):
    """
    SubscriptionException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class TournamentException(BaseApiException):
    """
    TournamentException class, raised when the tournament data breaks a rule
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)


class CompanyException(BaseApiException):
    """
    CompanyException class, raised when the data of a store breaks a rule
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)


class StoreCreditException(BaseApiException):
    """
    StoreCreditException class, raised when a store credit movement is refused

    It is a 400 and not a 409 on purpose: the movement that would overdraw a
    balance, or the manual grant that arrived without a note, is a request the
    counter has to correct before sending it again — not a race with another
    writer. `details` carries the balance that is actually available, so the
    screen can write its own sentence about it instead of parsing the prose.
    """

    def __init__(
        self,
        error_message: str,
        details: Optional[dict] = None,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST, details=details)


class ExternalServiceException(BaseApiException):
    """
    ExternalServiceException class, raised when a third party service is down.

    It tells the client the failure is not its fault and that retrying, or
    falling back to manual input, is the way forward.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.SERVICE_UNAVAILABLE, reason)


class BadGatewayException(BaseApiException):
    """
    BadGatewayException class, raised when a third party API the answer
    depends on failed or answered something unusable, and there is nothing
    stored to answer with instead.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.BAD_GATEWAY, reason)


class UnprocessableException(BaseApiException):
    """
    UnprocessableException class, raised when the body is well formed but one
    of its values breaks a rule that depends on stored data, such as a card in
    a section the game of the tournament does not have.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
        details: Optional[dict] = None,
    ):
        super().__init__(error_message, HTTPStatus.UNPROCESSABLE_ENTITY, reason, details)


class PayloadTooLargeException(BaseApiException):
    """
    PayloadTooLargeException class, raised when an upload is bigger than the limit.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, reason)


class UnsupportedMediaTypeException(BaseApiException):
    """
    UnsupportedMediaTypeException class, raised when an upload is not a format the API takes.
    """

    def __init__(
        self,
        error_message: str,
        reason: Optional[str] = None,
    ):
        super().__init__(error_message, HTTPStatus.UNSUPPORTED_MEDIA_TYPE, reason)
