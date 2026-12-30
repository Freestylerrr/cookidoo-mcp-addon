"""
Wrapper around alexandrepa/mcp-cookidoo that adds:
  - a minimal OAuth 2.1 "shim" so Claude's custom-connector UI (which only
    offers OAuth, not a raw header field) can authenticate. The shim does
    NOT weaken security: completing it still requires knowing MCP_API_KEY,
    entered once on a small password page. The token it hands back to
    Claude IS the same MCP_API_KEY, so the existing bearer-token check on
    /mcp is unchanged and unaffected by anything that happens in the OAuth
    dance.
  - a simple per-IP rate limiter (in-memory, resets on restart)
  - a request body size cap
  - restrictive CORS on the MCP endpoint itself
  - fixed / additional tools (get_recipe_details, search_recipes,
    get_collections, custom recipe tools) registered on top of upstream's FastMCP instance

Upstream's server.py is used unmodified. cookidoo_service.py and schemas.py
are replaced and guided.py is added at build time (see the Dockerfile).
"""
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import sys
import time
from collections import defaultdict, deque

sys.path.insert(0, "/app/mcp-cookidoo")

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s cookidoo-mcp: %(message)s",
)
log = logging.getLogger("cookidoo-mcp-wrapper")

API_KEY = os.environ.get("MCP_API_KEY", "")
PORT = int(os.environ.get("MCP_PORT", "8765"))
RATE_LIMIT = int(os.environ.get("MCP_RATE_LIMIT_PER_MINUTE", "30"))
PUBLIC_URL = os.environ.get("MCP_PUBLIC_URL", "").rstrip("/")
MAX_BODY_BYTES = 512 * 1024
CODE_TTL_SECONDS = 300
TOKEN_TTL_SECONDS = 34_560_000

if not API_KEY:
    log.error("MCP_API_KEY not set - refusing to start")
    sys.exit(1)

if not PUBLIC_URL:
    log.error("MCP_PUBLIC_URL not set - required to build correct OAuth metadata URLs")
    sys.exit(1)

import server as upstream  # noqa: E402

mcp = None
for attr_name in ("mcp", "app", "server"):
    candidate = getattr(upstream, attr_name, None)
    if candidate is not None and hasattr(candidate, "http_app"):
        mcp = candidate
        break

if mcp is None:
    log.error(
        "Could not locate a FastMCP instance in upstream server.py "
        "(checked attributes: mcp, app, server)."
    )
    sys.exit(1)

# Some development copies of mcp-cookidoo ship a debug_cookidoo tool that
# dumps the API client's internal state (including auth data). It is not in
# the pinned upstream commit, but remove it defensively in case it ever
# appears, so it can never be called through this internet-facing server.
for _debug_tool_name in ("debug_cookidoo",):
    try:
        mcp.remove_tool(_debug_tool_name)
        log.info("Removed unsafe upstream tool: %s", _debug_tool_name)
    except Exception as exc:  # tool may not exist under this name/version
        log.warning("Could not remove tool %s (may not exist): %s", _debug_tool_name, exc)


# ---------------------------------------------------------------------------
# Fixes for known upstream bugs. Rather than editing upstream's server.py
# directly, the affected tools are replaced/added here.
#
# Bug 1: upstream's get_recipe_details looks for `ingredient.quantity`,
#        but the underlying cookidoo-api library's CookidooIngredient
#        dataclass has no `quantity` field - the amount is actually in
#        `description`. Result: quantities were always silently dropped.
# Bug 2: upstream prints `total_time`/`active_time` as "X minutes" without
#        converting - but cookidoo-api returns these in *seconds*.
# Bug 3: upstream's upload_custom_recipe returns a broken recipe link
#        ("https://https://..." and a path that does not exist).
# Note:  cookidoo-api's CookidooShoppingRecipeDetails has no steps/
#        instructions field at all - Cookidoo's API does not expose
#        step-by-step cooking instructions through this endpoint. This is
#        an upstream API limitation, not something we can patch around.
# ---------------------------------------------------------------------------

try:
    mcp.remove_tool("get_recipe_details")
except Exception:
    pass


@mcp.tool()
async def get_recipe_details(recipe_id: str) -> str:
    """Get detailed information about a specific Cookidoo recipe by its ID.

    Returns name, servings, timing, difficulty, and ingredients with
    quantities. Note: Cookidoo's API does not provide step-by-step cooking
    instructions through this endpoint - only ingredients and metadata.
    You must be connected first using connect_to_cookidoo.

    Args:
        recipe_id: The Cookidoo recipe ID (e.g., "r59322", "r907015")
    """
    api = getattr(upstream, "_cookidoo_api", None)
    if not api:
        return "Not connected. Please run 'connect_to_cookidoo' first."

    try:
        recipe = await api.get_recipe_details(recipe_id)
    except Exception as exc:
        return f"Failed to get recipe details: {exc}"

    lines = ["Recipe Details:", "", f"Name: {recipe.name}", f"ID: {recipe.id}", ""]

    if getattr(recipe, "serving_size", None):
        lines.append(f"Servings: {recipe.serving_size}")
    if getattr(recipe, "active_time", None):
        lines.append(f"Active Time: {recipe.active_time // 60} minutes")
    if getattr(recipe, "total_time", None):
        lines.append(f"Total Time: {recipe.total_time // 60} minutes")
    if getattr(recipe, "difficulty", None):
        lines.append(f"Difficulty: {recipe.difficulty}")
    lines.append("")

    ingredients = getattr(recipe, "ingredients", None)
    if ingredients:
        lines.append("Ingredients:")
        for ing in ingredients:
            name = getattr(ing, "name", "") or ""
            desc = getattr(ing, "description", "") or ""
            if desc and name:
                lines.append(f"  - {desc} {name}")
            elif name:
                lines.append(f"  - {name}")
            elif desc:
                lines.append(f"  - {desc}")
        lines.append("")

    utensils = getattr(recipe, "utensils", None)
    if utensils:
        lines.append(f"Utensils: {', '.join(utensils)}")
        lines.append("")

    notes = getattr(recipe, "notes", None)
    if notes:
        lines.append("Notes:")
        for note in notes:
            lines.append(f"  - {note}")
        lines.append("")

    if getattr(recipe, "url", None):
        lines.append(f"URL: {recipe.url}")

    lines.append("\n(No step-by-step instructions available via API - only ingredients/metadata.)")

    return "\n".join(lines)


@mcp.tool()
async def search_recipes(query: str, limit: int = 5) -> str:
    """Search for recipes on Cookidoo by keyword or ingredient.

    Args:
        query: Search query, e.g. "polevka z hlivy", "kureci rizoto"
        limit: Maximum number of results to return (default 5, max 10)
    """
    api = getattr(upstream, "_cookidoo_api", None)
    if not api:
        return "Not connected. Please run 'connect_to_cookidoo' first."

    limit = min(limit, 10)
    session = api._session
    localization = api.localization
    base = str(api.api_endpoint)
    lang = localization.language
    country = localization.country_code

    candidates = [
        f"{base}/search/{lang}?context=recipes&countries={country}&query={query}&take={limit}",
        f"{base}/api/search?query={query}&locale={lang}&take={limit}",
        f"{base}/recipes/{lang}?query={query}&take={limit}",
        f"{base}/api/recipes?query={query}&locale={lang}&take={limit}",
        f"{base}/foundation/{lang}/search?query={query}&context=recipes",
    ]

    import json as _json

    try:
        for url in candidates:
            async with session.get(url, headers=api._api_headers) as resp:
                status = resp.status
                content_type = resp.headers.get("Content-Type", "")
                raw = await resp.text()

                if status == 200 and "application/json" in content_type:
                    data = _json.loads(raw)
                    hits = (
                        data.get("data") or data.get("hits") or data.get("results")
                        or data.get("recipes") or data.get("items")
                        or (data if isinstance(data, list) else [])
                    )
                    if not hits:
                        return f"Search OK but no results for '{query}'.\nURL: {url}"

                    lines = [f"Search results for '{query}':", ""]
                    for i, hit in enumerate(hits[:limit], 1):
                        recipe_id = hit.get("id") or hit.get("recipeId") or "?"
                        name = hit.get("name") or hit.get("title") or "?"
                        total_time = hit.get("totalTime") or hit.get("total_time")
                        difficulty = hit.get("difficulty")
                        lines.append(f"{i}. {name}")
                        lines.append(f"   ID: {recipe_id}")
                        if total_time:
                            mins = total_time // 60 if total_time > 100 else total_time
                            lines.append(f"   Time: {mins} min")
                        if difficulty:
                            lines.append(f"   Difficulty: {difficulty}")
                        lines.append("")
                    return "\n".join(lines)

        diag = "No search endpoint worked. Results:\n\n"
        for url in candidates:
            async with session.get(url, headers=api._api_headers) as resp:
                diag += f"[{resp.status}] {url}\n"
        return diag

    except Exception as exc:
        return f"Search failed: {exc}"

# ---------------------------------------------------------------------------
# Additional tool: get_collections - read the user's Cookidoo collections.
# Requires cookidoo-api with get_custom_collections() /
# get_managed_collections() (present in the pinned 0.17.2).
# ---------------------------------------------------------------------------

try:
    mcp.remove_tool("get_collections")
except Exception:
    pass


@mcp.tool()
async def get_collections(collection_type: str = "custom", page: int = 0) -> str:
    """List Cookidoo collections and the recipes saved inside them.

    Args:
        collection_type: "custom" for your own created collections (default),
            or "managed" for Cookidoo's curated collections you've added.
        page: Page number, for accounts with many collections (default 0).
    """
    api = getattr(upstream, "_cookidoo_api", None)
    if not api:
        return "Not connected. Please run 'connect_to_cookidoo' first."

    try:
        if collection_type == "managed":
            collections = await api.get_managed_collections(page=page)
        else:
            collections = await api.get_custom_collections(page=page)
    except Exception as exc:
        return f"Failed to get {collection_type} collections: {exc}"

    if not collections:
        return f"No {collection_type} collections found (page {page})."

    lines = [f"{collection_type.capitalize()} collections (page {page}):", ""]
    for coll in collections:
        lines.append(f"- {coll.name} (ID: {coll.id})")
        if getattr(coll, "description", None):
            lines.append(f"  {coll.description}")
        for chapter in getattr(coll, "chapters", None) or []:
            if getattr(chapter, "name", None):
                lines.append(f"  [{chapter.name}]")
            for recipe in chapter.recipes:
                total_time = getattr(recipe, "total_time", None)
                mins = None
                if total_time:
                    mins = total_time // 60 if total_time > 100 else total_time
                time_str = f" ({mins} min)" if mins else ""
                lines.append(f"    - {recipe.name} (ID: {recipe.id}){time_str}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Custom recipes: replacement for upstream's upload_custom_recipe (Bug 3 above)
# with guided-cooking steps, plus tools to read and update a custom recipe.
# ---------------------------------------------------------------------------

try:
    mcp.remove_tool("upload_custom_recipe")
except Exception:
    pass

RECIPE_FORMAT = """
The recipe is a JSON object: name, ingredients (list of strings such as
"250 g flour"), steps, servings (1-20), prep_time and total_time (minutes) and
hints (list of strings). It can be written directly, without calling
generate_recipe_structure, which only supports plain-text steps.

Each step is plain text or an object for guided cooking:
- Link ingredients so that they can be weighed on the Thermomix. "text" is the
  part of the step to highlight, "ingredient" the line of the ingredient list:
  {"text": "Add 250 g flour.",
   "ingredients": [{"text": "250 g flour", "ingredient": "250 g flour"}]}
- Preset the machine. The text holds one {settings} placeholder per setting,
  replaced by the written setting; best alone in its own step:
  {"text": "{settings}",
   "settings": [{"time": 180, "temperature": "37", "speed": "2"}]}
  Times are in seconds. "mode" is one of:
  manual (default): time, speed ("soft", "0.5" to "10"), optional temperature
    ("37" to "120" or "varoma") and reverse (true/false)
  dough: time
  browning: time, temperature ("140" to "160"), power ("gentle"/"intense")
  steaming: time, speed (up to "5"), reverse, accessory ("varoma",
    "simmering_basket", "varoma_and_simmering_basket")
  turbo: time (0.5, 1 or 2), pulses
  blend: time, speed
  warm_up: temperature, speed
  rice_cooker: nothing else
"""


def _cookidoo_service():
    if not getattr(upstream, "_cookidoo_api", None):
        return None
    return getattr(upstream, "_cookidoo_service", None)


def _parse_recipe(recipe_json: str):
    return upstream.CustomRecipe.model_validate_json(recipe_json)


@mcp.tool(
    description="Upload a new custom recipe to your Cookidoo account. To change a "
    "recipe that was already uploaded, use update_custom_recipe.\n" + RECIPE_FORMAT
)
async def upload_custom_recipe(recipe_json: str) -> str:
    service = _cookidoo_service()
    if not service:
        return "Not connected. Please run 'connect_to_cookidoo' first."
    try:
        recipe = _parse_recipe(recipe_json)
    except ValueError as exc:
        return f"Invalid recipe data: {exc}"
    try:
        recipe_id = await service.create_custom_recipe(recipe)
    except Exception as exc:
        return f"Upload failed: {exc}"
    return (
        f"Recipe '{recipe.name}' created successfully!\n\n"
        f"Recipe ID: {recipe_id}\nURL: {service._recipe_url(recipe_id)}"
    )


@mcp.tool(
    description="Replace the whole content of an existing custom recipe (its photo "
    "is kept). Send the complete recipe, not only the changes.\n" + RECIPE_FORMAT
)
async def update_custom_recipe(recipe_id: str, recipe_json: str) -> str:
    service = _cookidoo_service()
    if not service:
        return "Not connected. Please run 'connect_to_cookidoo' first."
    try:
        recipe = _parse_recipe(recipe_json)
    except ValueError as exc:
        return f"Invalid recipe data: {exc}"
    try:
        await service.update_custom_recipe(recipe_id, recipe)
    except Exception as exc:
        return f"Update failed, the recipe may be partly updated: {exc}"
    return (
        f"Recipe '{recipe.name}' updated successfully!\n\n"
        f"Recipe ID: {recipe_id}\nURL: {service._recipe_url(recipe_id)}"
    )


@mcp.tool()
async def get_custom_recipe(recipe_id: str) -> str:
    """Get one of your own custom recipes as Cookidoo's raw JSON.

    Includes the steps with their annotations (linked ingredients and machine
    settings).

    Args:
        recipe_id: ID of the custom recipe, as returned by upload_custom_recipe
            or as found at the end of its created-recipes URL
    """
    service = _cookidoo_service()
    if not service:
        return "Not connected. Please run 'connect_to_cookidoo' first."
    try:
        recipe = await service.get_custom_recipe(recipe_id)
    except Exception as exc:
        return f"Failed to get custom recipe: {exc}"
    return json.dumps(recipe, ensure_ascii=False, indent=1)


class RateLimiter:
    def __init__(self, limit_per_minute: int):
        self.limit = limit_per_minute
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, ip: str) -> bool:
        now = time.monotonic()
        window = self.hits[ip]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.limit:
            return False
        window.append(now)
        return True


mcp_limiter = RateLimiter(RATE_LIMIT)
auth_limiter = RateLimiter(10)


class McpSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"

        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > MAX_BODY_BYTES:
            log.warning("Rejected oversized request from %s (%s bytes)", client_ip, content_length)
            return JSONResponse({"error": "payload too large"}, status_code=413)

        if not mcp_limiter.allow(client_ip):
            log.warning("Rate limit exceeded for %s", client_ip)
            return JSONResponse({"error": "rate limit exceeded"}, status_code=429)

        auth_header = request.headers.get("authorization", "")
        provided = auth_header[7:] if auth_header.lower().startswith("bearer ") else ""
        if not provided or not hmac.compare_digest(provided, API_KEY):
            log.warning("Unauthorized request from %s (path=%s)", client_ip, request.url.path)
            return JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={
                    "WWW-Authenticate": (
                        f'Bearer resource_metadata="{PUBLIC_URL}/.well-known/oauth-protected-resource"'
                    )
                },
            )

        # Defense in depth: block calls to known-unsafe upstream tools even
        # if removal from the tool registry above ever silently fails (e.g.
        # after an upstream update renames internals). Cheap body sniff,
        # bounded by MAX_BODY_BYTES already enforced above.
        if request.method == "POST":
            body = await request.body()
            if b'"debug_cookidoo"' in body:
                log.warning("Blocked call to disabled tool debug_cookidoo from %s", client_ip)
                return JSONResponse({"error": "tool disabled"}, status_code=403)

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response


mcp_asgi = mcp.http_app()
mcp_asgi.add_middleware(McpSecurityMiddleware)
mcp_asgi.add_middleware(CORSMiddleware, allow_origins=[], allow_credentials=False)


_clients: dict[str, dict] = {}
_codes: dict[str, dict] = {}


def _prune_expired(store: dict):
    now = time.time()
    for k in [k for k, v in store.items() if v.get("exp", 0) < now]:
        store.pop(k, None)


async def oauth_authorization_server_metadata(request: Request):
    return JSONResponse(
        {
            "issuer": PUBLIC_URL,
            "authorization_endpoint": f"{PUBLIC_URL}/authorize",
            "token_endpoint": f"{PUBLIC_URL}/token",
            "registration_endpoint": f"{PUBLIC_URL}/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
        }
    )


async def oauth_protected_resource_metadata(request: Request):
    return JSONResponse({"resource": f"{PUBLIC_URL}/mcp", "authorization_servers": [PUBLIC_URL]})


async def register_client(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    redirect_uris = body.get("redirect_uris") or []
    if not isinstance(redirect_uris, list) or not redirect_uris:
        return JSONResponse(
            {"error": "invalid_client_metadata", "error_description": "redirect_uris required"},
            status_code=400,
        )

    client_id = secrets.token_urlsafe(16)
    _clients[client_id] = {"redirect_uris": redirect_uris, "exp": time.time() + 60 * 60 * 24 * 400}
    _prune_expired(_clients)

    return JSONResponse(
        {
            "client_id": client_id,
            "client_id_issued_at": int(time.time()),
            "redirect_uris": redirect_uris,
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
        status_code=201,
    )


def _login_page(error: str, hidden_fields: dict) -> str:
    inputs = "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(str(v))}">'
        for k, v in hidden_fields.items()
    )
    error_html = f'<p style="color:#c0392b">{html.escape(error)}</p>' if error else ""
    return f"""<!DOCTYPE html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cookidoo MCP</title></head>
<body style="font-family:sans-serif;max-width:400px;margin:60px auto;padding:0 16px">
<h2>Cookidoo MCP Server</h2>
<p>Enter your API key to authorize Claude.</p>
{error_html}
<form method="POST" action="/authorize/approve">
{inputs}
<input type="password" name="api_key" placeholder="API key" autofocus
  style="width:100%;padding:8px;box-sizing:border-box;margin-bottom:12px">
<button type="submit" style="width:100%;padding:10px">Authorize</button>
</form>
</body></html>"""


async def authorize_form(request: Request):
    q = request.query_params
    client_id = q.get("client_id", "")
    redirect_uri = q.get("redirect_uri", "")
    client = _clients.get(client_id)
    if not client or redirect_uri not in client["redirect_uris"]:
        return HTMLResponse(
            "<p>Unknown client or redirect_uri. Reconnect the connector in Claude.</p>", status_code=400
        )

    hidden = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": q.get("state", ""),
        "code_challenge": q.get("code_challenge", ""),
        "code_challenge_method": q.get("code_challenge_method", "S256"),
    }
    return HTMLResponse(_login_page("", hidden))


async def authorize_submit(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    if not auth_limiter.allow(client_ip):
        return HTMLResponse("<p>Too many attempts. Wait a minute and try again.</p>", status_code=429)

    form = await request.form()
    client_id = form.get("client_id", "")
    redirect_uri = form.get("redirect_uri", "")
    state = form.get("state", "")
    code_challenge = form.get("code_challenge", "")
    code_challenge_method = form.get("code_challenge_method", "S256")
    provided_key = form.get("api_key", "")

    client = _clients.get(client_id)
    if not client or redirect_uri not in client["redirect_uris"]:
        return HTMLResponse(
            "<p>Unknown client or redirect_uri. Reconnect the connector in Claude.</p>", status_code=400
        )

    if not provided_key or not hmac.compare_digest(provided_key, API_KEY):
        log.warning("Failed OAuth login attempt from %s", client_ip)
        hidden = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
        }
        return HTMLResponse(_login_page("Wrong API key.", hidden), status_code=401)

    code = secrets.token_urlsafe(32)
    _codes[code] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "exp": time.time() + CODE_TTL_SECONDS,
    }
    _prune_expired(_codes)

    sep = "&" if "?" in redirect_uri else "?"
    location = f"{redirect_uri}{sep}code={code}"
    if state:
        location += f"&state={state}"
    return RedirectResponse(location, status_code=302)


def _verify_pkce(code_verifier: str, code_challenge: str, method: str) -> bool:
    if method != "S256" or not code_verifier or not code_challenge:
        return False
    digest = hashlib.sha256(code_verifier.encode()).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return hmac.compare_digest(expected, code_challenge)


async def token_endpoint(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    if not auth_limiter.allow(client_ip):
        return JSONResponse({"error": "slow_down"}, status_code=429)

    form = await request.form()
    grant_type = form.get("grant_type", "")

    if grant_type == "authorization_code":
        code = form.get("code", "")
        entry = _codes.pop(code, None)
        if not entry or entry["exp"] < time.time():
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if form.get("redirect_uri", "") != entry["redirect_uri"]:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if not _verify_pkce(
            form.get("code_verifier", ""), entry["code_challenge"], entry["code_challenge_method"]
        ):
            return JSONResponse(
                {"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400
            )

        return JSONResponse(
            {
                "access_token": API_KEY,
                "token_type": "Bearer",
                "expires_in": TOKEN_TTL_SECONDS,
                "refresh_token": API_KEY,
            }
        )

    if grant_type == "refresh_token":
        refresh_token = form.get("refresh_token", "")
        if not refresh_token or not hmac.compare_digest(refresh_token, API_KEY):
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        return JSONResponse(
            {
                "access_token": API_KEY,
                "token_type": "Bearer",
                "expires_in": TOKEN_TTL_SECONDS,
                "refresh_token": API_KEY,
            }
        )

    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


app = Starlette(
    routes=[
        Route("/.well-known/oauth-authorization-server", oauth_authorization_server_metadata, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource", oauth_protected_resource_metadata, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource/mcp", oauth_protected_resource_metadata, methods=["GET"]),
        Route("/register", register_client, methods=["POST"]),
        Route("/authorize", authorize_form, methods=["GET"]),
        Route("/authorize/approve", authorize_submit, methods=["POST"]),
        Route("/token", token_endpoint, methods=["POST"]),
        Mount("/", app=mcp_asgi),
    ],
    lifespan=mcp_asgi.lifespan,
)

if __name__ == "__main__":
    import uvicorn

    log.info(
        "Cookidoo MCP wrapper starting on 0.0.0.0:%s (public_url=%s, rate limit=%s/min/IP)",
        PORT, PUBLIC_URL, RATE_LIMIT,
    )
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
