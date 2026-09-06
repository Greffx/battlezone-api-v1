"""
Handler de exceções da API.

Registra falhas não tratadas com stack trace completo e devolve
resposta genérica ao cliente, sem expor detalhes internos.
"""

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

"""Registra handlers de exceções na aplicação FastAPI.
Deve ser chamado uma única vez, na inicialização.
Args:
    app (FastAPI): Instância da aplicação FastAPI.
"""
def register_exception_handlers(app: FastAPI) -> None:
    """Registra handlers de exceções na aplicação FastAPI.
    Deve ser chamado uma única vez, na inicialização.
    Args:
        app (FastAPI): Instância da aplicação FastAPI.
    """
    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        """Handler para exceções não tratadas.

        Registra o erro com stack trace completo e devolve resposta genérica ao cliente.

        Args:
            request (Request): Objeto de requisição.
            exc (Exception): Exceção não tratada.

        Returns:
            JSONResponse: Resposta JSON com detalhes do erro.
        """
        logger.debug(exc)

        error_id = uuid.uuid4().hex[:12]
        logger.exception(
            "[%s] Erro não tratado em %s %s | client=%s",
            error_id,
            request.method,
            request.url.path,
            request.headers.get(
                "cf-connecting-ip",
                request.client.host if request.client else "-",
            ),
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Erro interno do servidor",
                "error_id": error_id,
            },
        )
