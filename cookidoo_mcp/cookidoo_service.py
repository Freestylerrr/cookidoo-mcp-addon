"""
Cookidoo Service

Module to encapsulate all cookidoo-api logic for interacting with the Cookidoo platform.

Based on cookidoo_service.py from alexandrepa/mcp-cookidoo (MIT), modified for
this add-on: the Cookidoo locale is read from COOKIDOO_COUNTRY /
COOKIDOO_LANGUAGE instead of being hardcoded, and TLS certificate
verification is left enabled. Custom recipes support guided-cooking steps and
can be read and updated.
"""

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
from aiohttp import ClientSession
from cookidoo_api import Cookidoo, CookidooConfig
from cookidoo_api.helpers import (
    get_localization_options,
)

from guided import to_instruction
from schemas import CustomRecipe


JSON = "application/json"
FULL_RECIPE = "application/vnd.vorwerk.customer-recipe.full+json"
RECIPE_ID_RE = re.compile(r"[0-9A-Za-z]{10,40}")
THERMOMIX_MODELS = ("TM5", "TM6", "TM7")
DEFAULT_THERMOMIX_MODEL = "TM7"


def get_thermomix_model() -> str:
    """Return the configured Thermomix model, or the default if it is not valid."""
    model = os.getenv("THERMOMIX_MODEL", "").strip().upper()
    return model if model in THERMOMIX_MODELS else DEFAULT_THERMOMIX_MODEL


def load_cookidoo_credentials() -> tuple[str, str]:
    """
    Load Cookidoo credentials from .env file.

    Returns:
        tuple[str, str]: Email and password

    Raises:
        ValueError: If credentials are not found in environment variables
    """
    load_dotenv(Path(__file__).parent / '.env')

    email = os.getenv("COOKIDOO_EMAIL")
    password = os.getenv("COOKIDOO_PASSWORD")

    if not email or not password:
        raise ValueError(
            "Missing Cookidoo credentials. Please set COOKIDOO_EMAIL and "
            "COOKIDOO_PASSWORD in your .env file"
        )

    return email, password


class CookidooService:
    """Service class for managing Cookidoo API interactions."""

    def __init__(self, email: str, password: str):
        """
        Initialize the Cookidoo service with credentials.

        Args:
            email: Cookidoo account email
            password: Cookidoo account password
        """
        self.email = email
        self.password = password
        self._api_client: Optional[Cookidoo] = None
        self._session: Optional[ClientSession] = None

    async def login(self) -> Cookidoo:
        """
        Authenticate with Cookidoo and return the API client.

        Returns:
            Cookidoo: Authenticated Cookidoo API client

        Raises:
            Exception: If authentication fails
        """
        try:
            self._session = ClientSession()

            load_dotenv(Path(__file__).parent / '.env')
            country = os.getenv("COOKIDOO_COUNTRY", "cz").lower()
            language = os.getenv("COOKIDOO_LANGUAGE", "cs-CZ")

            localization_options = await get_localization_options(country=country, language=language)
            if not localization_options:
                raise ValueError(f"No localization found for country='{country}', language='{language}'")

            config = CookidooConfig(
                email=self.email,
                password=self.password,
                localization=localization_options[0],
            )

            self._api_client = Cookidoo(session=self._session, cfg=config)
            await self._api_client.login()

            return self._api_client

        except Exception as e:
            if self._session:
                await self._session.close()
            raise Exception(f"Failed to authenticate with Cookidoo: {str(e)}") from e

    async def close(self) -> None:
        """Close the aiohttp session."""
        if self._session:
            await self._session.close()

    def _recipe_url(self, recipe_id: Optional[str] = None) -> str:
        """URL of the custom recipes endpoint, or of one custom recipe."""
        if not self._api_client or not self._session:
            raise Exception("Not authenticated. Please call login() first.")
        if recipe_id is not None and not RECIPE_ID_RE.fullmatch(recipe_id):
            raise ValueError(f"Invalid custom recipe ID: {recipe_id!r}")
        base = str(self._api_client.api_endpoint).rstrip("/")
        url = f"{base}/created-recipes/{self._api_client.localization.language}"
        return f"{url}/{recipe_id}" if recipe_id else url

    async def _request(
        self, method: str, url: str, data: Optional[dict] = None, accept: str = JSON
    ) -> tuple[int, str]:
        """
        Send a request to Cookidoo and return its status and body.

        cookidoo-api 0.17.2 authenticates via session cookies, which aiohttp
        sends automatically; there is no bearer token.
        """
        async with self._session.request(
            method, url, json=data, headers={"Accept": accept}
        ) as response:
            return response.status, await response.text()

    async def create_custom_recipe(self, recipe: CustomRecipe) -> str:
        """
        Create a new custom recipe and return its ID.

        If its content is rejected, the incomplete recipe is deleted again.
        """
        parts = self._recipe_parts(recipe)
        status, body = await self._request(
            "POST", self._recipe_url(), {"recipeName": recipe.name}
        )
        if status != 200:
            raise Exception(f"Failed to create recipe. Status: {status}, Error: {body[:300]}")
        recipe_id = json.loads(body).get("recipeId")
        if not recipe_id:
            raise Exception("No recipe ID returned from creation")

        try:
            await asyncio.sleep(5)
            await self._send_parts(recipe_id, parts, probe_lines=True)
        except Exception as e:
            try:
                await self._api_client.remove_custom_recipe(recipe_id)
            except Exception as cleanup_error:
                raise Exception(
                    f"{e} | The incomplete recipe {recipe_id} could not be "
                    f"deleted, please remove it manually: {cleanup_error}"
                ) from e
            raise Exception(f"{e} | The incomplete recipe was deleted.") from e
        return recipe_id

    async def update_custom_recipe(self, recipe_id: str, recipe: CustomRecipe) -> None:
        """Replace the content of an existing custom recipe, keeping its photo."""
        parts = self._recipe_parts(recipe)
        await self._send_parts(recipe_id, parts, probe_lines=False)

    async def get_custom_recipe(self, recipe_id: str) -> dict:
        """Return a custom recipe as Cookidoo's raw JSON."""
        status, body = await self._request(
            "GET", self._recipe_url(recipe_id), accept=FULL_RECIPE
        )
        if status != 200:
            raise Exception(f"Failed to get recipe. Status: {status}, Error: {body[:300]}")
        return json.loads(body)

    def _recipe_parts(self, recipe: CustomRecipe) -> dict[str, dict]:
        """Recipe content grouped by part, so that a rejection can be narrowed down."""
        language = self._api_client.localization.language
        return {
            "name": {"name": recipe.name},
            "tools": {"tools": [get_thermomix_model()]},
            "servings": {"yield": {"value": recipe.servings, "unitText": "portion"}},
            "times": {
                "prepTime": recipe.prep_time * 60,
                "cookTime": max(0, recipe.total_time - recipe.prep_time) * 60,
                "totalTime": recipe.total_time * 60,
            },
            "ingredients": {
                "ingredients": [
                    {"type": "INGREDIENT", "text": text} for text in recipe.ingredients
                ]
            },
            "hints": {"hints": "\n".join(recipe.hints or [])},
            "steps": {
                "instructions": [to_instruction(step, language) for step in recipe.steps]
            },
        }

    async def _send_parts(
        self, recipe_id: str, parts: dict[str, dict], probe_lines: bool
    ) -> None:
        """
        Fill in a recipe. Raises an exception naming the parts that were rejected.

        The steps go in a separate request, like in Cookidoo's own editor, which
        rejects them when they are combined with the rest. With probe_lines, each
        line of a rejected list is tried alone; that overwrites the list, so it
        must only be used for a recipe that is deleted afterwards.
        """
        url = self._recipe_url(recipe_id)

        async def patch(data: dict) -> Optional[str]:
            status, body = await self._request("PATCH", url, data)
            return None if status in (200, 204) else f"HTTP {status}: {body[:300]}"

        details = {
            key: value
            for part_name, part in parts.items()
            if part_name != "steps"
            for key, value in part.items()
        }
        pending = {}
        if await patch(details):
            pending = {name: part for name, part in parts.items() if name != "steps"}
        pending["steps"] = parts["steps"]

        rejected = []
        for part_name, part in pending.items():
            error = await patch(part)
            if not error:
                continue
            bad_lines = []
            if probe_lines and part_name in ("ingredients", "steps"):
                ((key, lines),) = part.items()
                for number, line in enumerate(lines, start=1):
                    if await patch({key: [line]}):
                        bad_lines.append(f"line {number} {line['text']!r}")
            detail = f" [{', '.join(bad_lines)}]" if bad_lines else ""
            rejected.append(f"{part_name}{detail} ({error})")
        if rejected:
            raise Exception("Cookidoo rejected: " + "; ".join(rejected))

    @property
    def api_client(self) -> Optional[Cookidoo]:
        """Get the current API client instance."""
        return self._api_client
