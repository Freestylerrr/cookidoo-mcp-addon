# Changelog

## 1.1.4

- Guided cooking in custom recipes: steps can link ingredients, so that they can
  be weighed on the Thermomix, and preset time, temperature, speed and modes.
- New tools `update_custom_recipe` and `get_custom_recipe`.
- Send the steps separately from the rest of the recipe, as Cookidoo rejects
  them in one request.

## 1.1.3

- New option `thermomix_model` (TM5 / TM6 / TM7, default TM7): the device that
  uploaded recipes are marked for. Previously always TM6.
- Fix the broken recipe link returned by `upload_custom_recipe`.

## 1.1.2

- `upload_custom_recipe`: when Cookidoo rejects a recipe, send its parts one by
  one and report exactly which part or line was rejected.
- Delete the incomplete recipe when an upload fails.
- Send the cooking time as total minus preparation time instead of 0.

## 1.1.1

- Fix `upload_custom_recipe` failing with "'Cookidoo' object has no attribute
  'auth_data'": use the logged-in session cookies instead of a bearer token.
- Do not block the server while waiting between recipe creation and update.

## 1.1.0

- Pin upstream `alexandrepa/mcp-cookidoo` to commit `6d45166`. Upstream `main`
  was rewritten in Oct 2026 and no longer builds with this add-on.
- Pin all Python dependencies to exact, tested versions (`requirements.lock.txt`).
- Re-enable TLS certificate verification for connections to Cookidoo.
- Documentation: OAuth sign-in flow, `public_url`, tool list.

## 1.0.0

- Initial version: remote MCP wrapper with API-key protected OAuth sign-in,
  per-IP rate limiting, request size cap, fixed `get_recipe_details`
  and `search_recipes`, new `get_collections`.
