# """
# Copyright 2025 Evertec
#
# EVERTEC PROPRIETARY/CONFIDENTIAL.
# """
# import logging
# from typing import Optional
#
# from redis import RedisError
# from redis.asyncio import Redis
#
# from application.domain.models.parameter import Parameter
#
# logger = logging.getLogger(__name__)
#
# PARAMETER_NOT_FOUND = "ParameterNotFound"
#
# class CacheClient:
#     """Cache client"""
#
#     def __init__(self, redis: Redis):
#         self.client = redis
#
#     async def get_cache_value(self, key: str) -> Optional[str]:
#         """
#         Get value from cache by key.
#
#         Args:
#             key (str): Key of the parameter.
#         Returns:
#             str | None: Value of the parameter.
#         Raises:
#             ClientError: If cache parameter is invalid.
#         """
#         try:
#             result = await self.client.get(key)
#
#             return result
#         except RedisError as exc:
#             logger.error("Error getting cache parameter: %s", exc)
#             return None
#
#     async def get_cache_values(
#         self, keys: list[str]
#     ) -> tuple[list[Parameter], list[str], list[str]]:
#         """
#         Get values from cache by keys, batch mode.
#
#         Args:
#             keys (list[str]): List of keys.
#         Returns:
#             list[Parameter]: List of parameter values.
#         Raises:
#             ClientError: If cache parameter is invalid.
#         """
#         try:
#             cache_responses: list[Parameter] = []
#             invalid_cache_responses: list[str] = []
#             keys_to_request: list[str] = []
#
#             results = await self.client.mget(keys)
#
#             if not results:
#                 return [], [], keys
#
#             results_dict = dict(zip(keys, results))
#
#             for key, value in results_dict.items():
#                 match value:
#                     case "ParameterNotFound":
#                         invalid_cache_responses.append(key)
#                     case None:
#                         keys_to_request.append(key)
#                     case _:
#                         cache_responses.append(Parameter(name=key, value=value, source="cache"))
#
#             return cache_responses, invalid_cache_responses, keys_to_request
#         except RedisError as exc:
#             logger.error("Error getting cache parameter: %s", exc)
#             return [], [], keys
#
#     async def set_cache_value(self, key, value) -> None:
#         """
#         Set value in cache by key.
#
#         Args:
#             key (str): Key of the parameter.
#             value (str): Value of the parameter.
#         Raises:
#             ClientError: If cache parameter is invalid.
#         """
#         try:
#             # ``ex`` sets an expire flag on key ``name`` for ``ex`` seconds.
#             await self.client.set(name=key, value=value, ex=1800)
#         except RedisError as exc:
#             logger.error("Error setting cache parameter: %s", exc)
