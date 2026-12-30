# Changelog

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
