# Cookidoo MCP – Home Assistant add-on

A Home Assistant add-on that runs a **remote MCP server for Cookidoo**, so
Claude (web, desktop and mobile) can search Cookidoo recipes, read their
ingredients, browse your collections and upload your own recipes.

> ## ⚠️ Unofficial
> This project is **not** affiliated with, endorsed by or supported by
> Vorwerk, Thermomix or Cookidoo. Cookidoo has no public API; this works through
> the community, reverse-engineered [cookidoo-api](https://github.com/miaucl/cookidoo-api)
> library and **may break at any time** when Cookidoo changes something.
> Use it at your own risk and in line with Cookidoo's terms of service.
> Thermomix and Cookidoo are trademarks of Vorwerk.

## Credits

The MCP server itself is **[mcp-cookidoo](https://github.com/alexandrepa/mcp-cookidoo)
by [alexandrepa](https://github.com/alexandrepa)** (MIT). All credit for the
Cookidoo tools goes there and to [miaucl/cookidoo-api](https://github.com/miaucl/cookidoo-api).

This repository only adds the Home Assistant packaging around it:

- remote HTTP transport, so it works as a Claude **custom connector** (not just Claude Desktop),
- sign-in protected by your own API key (a minimal OAuth flow that Claude's connector UI expects),
- per-IP rate limiting, request size limit, restrictive CORS,
- runs as an unprivileged user,
- fixed `get_recipe_details` (ingredient quantities, times in minutes), working `search_recipes`, new `get_collections`,
- configurable Cookidoo locale,
- upstream and all Python dependencies pinned to tested versions.

The add-on downloads upstream mcp-cookidoo at build time from its GitHub
repository (pinned commit `6d45166`); `cookidoo_service.py`, `schemas.py`
and `guided.py` are shipped here in a modified form.

## Installation

1. Home Assistant → **Settings → Add-ons → Add-on store** → ⋮ → **Repositories**.
2. Add `https://github.com/Freestylerrr/cookidoo-mcp-addon`.
3. Install **Cookidoo MCP Server**, fill in the configuration and start it.

Configuration, exposing it to the internet and adding it to Claude are
described in [cookidoo_mcp/DOCS.md](cookidoo_mcp/DOCS.md) (also shown in the
add-on's Documentation tab in Home Assistant).

**Short version:** you need your own Cookidoo account, a random `api_key`
(`openssl rand -hex 32`), and a public HTTPS URL on its own subdomain behind
a reverse proxy. In Claude you then add `https://<your-subdomain>/mcp` as a
custom connector and enter the `api_key` on the sign-in page.

## Security notes

- The `api_key` is the only thing protecting access. Whoever has it can use
  all tools, including **uploading recipes to your Cookidoo account**.
- Never expose the add-on's port directly or on the same hostname as the HA UI.
- Your Cookidoo password is stored in the add-on configuration in Home
  Assistant, like any other add-on option. Don't share HA backups carelessly.

## Limitations

- Cookidoo's API does not provide step-by-step cooking instructions for
  recipes, only ingredients and metadata.
- Tested on a single installation; architectures other than the one it was
  tested on may need to compile some Python packages on first build.

## Updating upstream

Upstream `main` was rewritten in October 2026 (v1.0.0: fastmcp 4,
cookidoo-api 0.19) and is **not** compatible with this add-on. Moving to it
means updating `run_server.py`, `cookidoo_service.py` and
`requirements.lock.txt` together, then testing before bumping the version.

## License

[MIT](LICENSE) – same as upstream mcp-cookidoo.
