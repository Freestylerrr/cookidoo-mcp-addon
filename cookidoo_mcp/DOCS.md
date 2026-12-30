# Cookidoo MCP Server

> **Unofficial.** Not affiliated with, endorsed by or supported by Vorwerk,
> Thermomix or Cookidoo. It talks to Cookidoo through the reverse-engineered
> [cookidoo-api](https://github.com/miaucl/cookidoo-api) library and can stop
> working whenever Cookidoo changes its internals.

Exposes [alexandrepa/mcp-cookidoo](https://github.com/alexandrepa/mcp-cookidoo)
as a remote MCP server, so it can be added as a custom connector in Claude
(web, desktop and mobile).

## Configuration

| Option | Description |
|---|---|
| `cookidoo_email` / `cookidoo_password` | Your Cookidoo login. |
| `cookidoo_country` / `cookidoo_language` | Cookidoo locale, e.g. `cz` / `cs`. |
| `thermomix_model` | Device that uploaded recipes are marked for: `TM5`, `TM6` or `TM7` (default). |
| `api_key` | Random secret of 32+ characters. Generate with `openssl rand -hex 32`. **Required.** |
| `rate_limit_per_minute` | Requests allowed per source IP per minute (default 30). |
| `public_url` | Exact public HTTPS URL the add-on is reachable at, without trailing slash, e.g. `https://cookidoo.example.com`. **Required.** |

The add-on refuses to start if `api_key`, the Cookidoo login or `public_url`
is missing, or if `api_key` is shorter than 32 characters.

## Exposing it to the internet

The add-on listens on port 8765 (plain HTTP). You are responsible for:

- a reverse proxy in front of it that terminates **TLS** (Claude requires HTTPS),
- a **separate hostname/subdomain** from your Home Assistant UI, so this
  endpoint is never reachable through the same vhost as HA itself,
- forwarding only that proxy to the internet, never port 8765 directly.

Note: behind a reverse proxy all requests come from the proxy's IP, so the
rate limit effectively applies to all clients together.

## Adding it to Claude

1. Claude → Settings → Connectors → **Add custom connector**.
2. URL: `<public_url>/mcp`, e.g. `https://cookidoo.example.com/mcp`.
3. Click **Connect**. A small page from the add-on opens and asks for your
   `api_key`. Enter it and confirm.

Anyone who knows the `api_key` has full access to the tools, including
uploading recipes to your Cookidoo account. Keep it secret; to revoke access,
change the key and reconnect.

## Tools

| Tool | What it does |
|---|---|
| `connect_to_cookidoo` | Logs in to Cookidoo. Must be called first. |
| `search_recipes` | Searches Cookidoo recipes by keyword or ingredient. |
| `get_recipe_details` | Name, servings, times, difficulty and ingredients with quantities. Cookidoo's API does not return the cooking steps. |
| `get_collections` | Lists your own (`custom`) or added curated (`managed`) collections and their recipes. |
| `generate_recipe_structure` | Validates a custom recipe before upload. |
| `upload_custom_recipe` | Creates a new custom recipe in your Cookidoo account, optionally with weighable ingredients and preset machine settings in its steps. |
| `update_custom_recipe` | Replaces the content of an existing custom recipe. |
| `get_custom_recipe` | Reads one of your custom recipes, including its steps. |
