"""
Cookidoo Service

Module to encapsulate all cookidoo-api logic for interacting with the Cookidoo platform.

Based on cookidoo_service.py from alexandrepa/mcp-cookidoo (MIT), modified for
this add-on: the Cookidoo locale is read from COOKIDOO_COUNTRY /
COOKIDOO_LANGUAGE instead of being hardcoded, and TLS certificate
verification is left enabled.
"""

import os
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
from aiohttp import ClientSession
from cookidoo_api import Cookidoo, CookidooConfig
from cookidoo_api.helpers import (
    get_localization_options,
)
import aiohttp
import time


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

    async def create_custom_recipe(
        self,
        name: str,
        ingredients: list[str],
        steps: list[str],
        servings: int = 4,
        prep_time: int = 30,
        total_time: int = 60,
        hints: Optional[list[str]] = None,
    ) -> str:
        """
        Create a completely new custom recipe from scratch using the undocumented API.

        Args:
            name: Recipe name
            ingredients: List of ingredient descriptions
            steps: List of cooking step descriptions
            servings: Number of servings (default: 4)
            prep_time: Preparation time in minutes (default: 30)
            total_time: Total cooking time in minutes (default: 60)
            hints: Optional list of hints/tips for the recipe

        Returns:
            str: The created recipe ID

        Raises:
            Exception: If recipe creation fails
        """
        if not self._api_client or not self._session:
            raise Exception("Not authenticated. Please call login() first.")

        try:
            auth_data = self._api_client.auth_data
            if not auth_data:
                raise Exception("No authentication data available")

            localization = self._api_client.localization
            url_parts = localization.url.split("/")
            base_url = f"{url_parts[0]}//{url_parts[2]}"
            locale = localization.language

            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_client.auth_data.access_token}"
            }

            api_session = self._api_client._session

            create_url = f"{base_url}/created-recipes/{locale}"
            create_data = {"recipeName": name}

            async with api_session.post(
                create_url, json=create_data, headers=headers
            ) as response:
                if response.status != 200:
                    error_text = await response.text()
                    raise Exception(
                        f"Failed to create recipe. Status: {response.status}, Error: {error_text}"
                    )

                result = await response.json()
                recipe_id = result.get("recipeId")

                if not recipe_id:
                    raise Exception("No recipe ID returned from creation")

            update_url = f"{base_url}/created-recipes/{locale}/{recipe_id}"

            update_data = {
                "name": name,
                "image": None,
                "isImageOwnedByUser": False,
                "tools": ["TM6"],
                "yield": {"value": servings, "unitText": "portion"},
                "prepTime": prep_time * 60,
                "cookTime": 0,
                "totalTime": total_time * 60,
                "ingredients": [{"type": "INGREDIENT", "text": ing} for ing in ingredients],
                "instructions": [{"type": "STEP", "text": step} for step in steps],
                "hints": "\n".join(hints) if hints and isinstance(hints, list) else (hints if hints else ""),
                "workStatus": "PRIVATE",
                "recipeMetadata": {
                    "requiresAnnotationsCheck": False
                }
            }

            time.sleep(5)

            async with api_session.patch(update_url, json=update_data, headers=headers) as response:
                response_text = await response.text()

                if response.status not in [200, 204]:
                    raise Exception(f"Failed to update recipe: {response_text}")

            return recipe_id

        except Exception as e:
            raise Exception(f"Failed to create custom recipe: {str(e)}") from e

    @property
    def api_client(self) -> Optional[Cookidoo]:
        """Get the current API client instance."""
        return self._api_client
