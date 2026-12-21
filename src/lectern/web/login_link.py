"""Local setup using a Moodle site’s advertised mobile login mode."""

import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import unquote, urlencode, urlsplit

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..instances import list_instance_names, save_verified_connection, sign_out_instance
from ..sites import Site

_ATTEMPT_COOKIE = "lectern_login_attempt"
_ATTEMPT_PATH = "/api/setup/login-link"
_ATTEMPT_SECONDS = 15 * 60
_NO_STORE = {"Cache-Control": "no-store"}
_ATTEMPT_KEY = secrets.token_bytes(32)
_MOBILE_SERVICE = "moodle_mobile_app"


async def _body(request: Request) -> dict:
    if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise HTTPException(403, "Open the dashboard on localhost to connect.")
    origin = f"{request.url.scheme}://{request.url.netloc}"
    if request.headers.get("origin") != origin:
        raise HTTPException(403, "Start the connection from the local setup page.")
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
        raise HTTPException(415, "Use the local setup form to connect.")
    try:
        if len(await request.body()) > 4096:
            raise HTTPException(413, "The request is too large.")
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "The connection request is invalid.") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "The connection request is invalid.")
    return body


def _base_url(value: object) -> str:
    """Take the Moodle root (including any install subdirectory)."""
    if not isinstance(value, str):
        raise HTTPException(400, "Enter your Moodle site URL.")
    raw = value.strip()
    if not raw or len(raw) > 1024 or re.search(r"[\s\x00-\x1f\x7f\\]", raw) or "?" in raw or "#" in raw:
        raise HTTPException(400, "Enter your Moodle site address without a query or fragment.")
    try:
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
        decoded_path = unquote(parsed.path)
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or any(part in {".", ".."} for part in decoded_path.split("/"))
            or "\\" in decoded_path or re.search(r"%2f", parsed.path, re.I)
            or re.search(r"[\x00-\x1f\x7f]", decoded_path)
        ):
            raise ValueError()
        normalized = httpx.URL(str(parsed._replace(path=parsed.path.rstrip("/")).geturl()))
        return str(normalized).rstrip("/")
    except (ValueError, httpx.InvalidURL):
        raise HTTPException(400, "Enter an HTTPS Moodle site address without credentials in the URL.") from None


def _same_site(advertised: object, base: str) -> bool:
    if not isinstance(advertised, str) or not advertised.startswith("https://"):
        return False
    try:
        return _base_url(advertised) == base
    except HTTPException:
        return False


def _public_config(base: str) -> dict:
    method = "tool_mobile_get_public_config"
    try:
        with httpx.Client(timeout=12, follow_redirects=False) as client:
            response = client.post(
                base + "/lib/ajax/service-nologin.php",
                params={"info": method},
                json=[{"index": 0, "methodname": method, "args": {}}],
            )
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Could not read Moodle’s settings. Check the site address, including any folder in its URL.") from None
    if (
        not isinstance(result, list) or not result or not isinstance(result[0], dict)
        or result[0].get("error") or not isinstance(result[0].get("data"), dict)
    ):
        raise HTTPException(502, "This site did not provide Moodle mobile settings. Check the site address.")
    data = result[0]["data"]
    if not _same_site(data.get("wwwroot"), base):
        raise HTTPException(400, "Use the exact HTTPS site address shown in your Moodle browser tab.")
    if data.get("enablewebservices") != 1 or data.get("enablemobilewebservice") != 1:
        raise HTTPException(409, "This Moodle site has mobile web services disabled.")
    if data.get("typeoflogin") not in (1, 2, 3):
        raise HTTPException(409, "This Moodle site uses a sign-in mode the dashboard does not support.")
    return data


def _sign(attempt: str) -> str:
    return hmac.new(_ATTEMPT_KEY, attempt.encode(), hashlib.sha256).hexdigest()


def _attempt(base: str, mode: str, passport: str) -> str:
    site_hash = hashlib.sha256(base.encode()).hexdigest()
    payload = f"{int(time.time())}.{mode}.{site_hash}.{passport}"
    return f"{payload}.{_sign(payload)}"


def _read_attempt(request: Request, base: str) -> tuple[str, str]:
    cookie = request.cookies.get(_ATTEMPT_COOKIE, "")
    pattern = r"([0-9]{1,12})\.(direct|browser)\.([a-f0-9]{64})\.([a-f0-9]{32})\.([a-f0-9]{64})"
    match = re.fullmatch(pattern, cookie)
    if match:
        timestamp, mode, site_hash, passport, signature = match.groups()
        if (
            hmac.compare_digest(_sign(cookie.rsplit(".", 1)[0]), signature)
            and 0 <= time.time() - int(timestamp) < _ATTEMPT_SECONDS
            and hmac.compare_digest(site_hash, hashlib.sha256(base.encode()).hexdigest())
        ):
            return mode, passport
    raise HTTPException(400, "Start a fresh sign-in from this page before connecting.")


async def start(request: Request) -> JSONResponse:
    base = _base_url((await _body(request)).get("baseUrl"))
    config = await run_in_threadpool(_public_config, base)
    mode = "direct" if config["typeoflogin"] == 1 else "browser"
    passport = secrets.token_hex(16)
    # Display the confirmed URL. Credentials only go to this exact HTTPS site.
    result = {"mode": mode, "baseUrl": base}
    if mode == "browser":
        launch = config.get("launchurl")
        expected_root = urlsplit(base)
        if launch:
            try:
                if not isinstance(launch, str):
                    raise ValueError()
                parts = urlsplit(launch)
                if (
                    parts.scheme != "https" or parts.netloc != expected_root.netloc
                    or not parts.path.startswith(expected_root.path + "/")
                    or not parts.path.endswith("/tool/mobile/launch.php")
                    or parts.query or parts.fragment
                    or _base_url(launch) != launch
                ):
                    raise ValueError()
            except (ValueError, HTTPException):
                raise HTTPException(409, "Moodle supplied an unsupported browser sign-in address.") from None
        else:
            launch = f"{base}/admin/tool/mobile/launch.php"
        query = urlencode({
            "service": _MOBILE_SERVICE, "passport": passport, "urlscheme": "lectern", "confirmed": "1",
        })
        result["url"] = f"{launch}?{query}"
    response = JSONResponse(result, headers=_NO_STORE)
    response.set_cookie(
        _ATTEMPT_COOKIE, _attempt(base, mode, passport), max_age=_ATTEMPT_SECONDS,
        path=_ATTEMPT_PATH, httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    return response


def _decode(handoff: str, base_url: str, passport: str) -> tuple[str, str | None]:
    prefix = "lectern://token="
    if not isinstance(handoff, str) or not handoff.strip().startswith(prefix):
        raise HTTPException(400, "Copy the app launch link from the Moodle page opened for this sign-in.")
    try:
        fields = base64.b64decode(handoff.strip()[len(prefix):], validate=True).decode("ascii").split(":::")
    except ValueError:
        raise HTTPException(400, "That login link looks incomplete. Copy the full link from Moodle.") from None
    if len(fields) not in (2, 3) or not re.fullmatch(r"[a-fA-F0-9]{32}", fields[1]):
        raise HTTPException(400, "That login link looks incomplete. Copy the full link from Moodle.")
    expected = hashlib.md5((base_url + passport).encode()).hexdigest()
    if not hmac.compare_digest(fields[0], expected):
        raise HTTPException(400, "That link belongs to a different sign-in attempt. Use the Moodle link opened from this window.")
    private_token = fields[2] if len(fields) == 3 else None
    if private_token and not re.fullmatch(r"[A-Za-z0-9]+", private_token):
        raise HTTPException(400, "That login link looks incomplete. Copy the full link from Moodle.")
    return fields[1], private_token or None


def _validate_and_save(base: str, mode: str, passport: str, body: dict) -> str:
    password = None
    if mode == "browser":
        token, private_token = _decode(body.get("handoff"), base, passport)
    else:
        username, password = body.get("username"), body.get("password")
        if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
            raise HTTPException(400, "Enter your Moodle username and password.")
        try:
            with httpx.Client(timeout=30, follow_redirects=False) as client:
                response = client.post(base + "/login/token.php", data={
                    "username": username.strip(), "password": password, "service": _MOBILE_SERVICE,
                })
                response.raise_for_status()
                credentials = response.json()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "Could not reach Moodle’s sign-in service.") from None
        token = credentials.get("token") if isinstance(credentials, dict) else None
        if not isinstance(token, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", token):
            raise HTTPException(401, "Moodle rejected the sign-in. Check your username and password or contact your Moodle administrator.")
        private_token = credentials.get("privatetoken")
        if not isinstance(private_token, str) or not re.fullmatch(r"[A-Za-z0-9]+", private_token):
            private_token = None
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(base + "/webservice/rest/server.php", data={
                "wstoken": token,
                "wsfunction": "core_webservice_get_site_info",
                "moodlewsrestformat": "json",
            })
            response.raise_for_status()
            info = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Could not verify the connection with Moodle. Try again in a moment.") from None
    if not isinstance(info, dict) or "exception" in info or type(info.get("userid")) is not int or info["userid"] <= 0:
        raise HTTPException(401, "Moodle rejected the connection. Start a fresh sign-in and try again.")
    if not _same_site(info.get("siteurl"), base):
        raise HTTPException(502, "Moodle returned a different site. Check the site address and try again.")
    label = info.get("sitename")
    if not isinstance(label, str) or not label.strip() or any(secret and secret in label for secret in (token, private_token, password)):
        label = urlsplit(base).netloc
    label = label.strip()[:128]
    try:
        return save_verified_connection(Site(
            id="", label=label, baseUrl=base, token=token,
            privateToken=private_token, userId=info["userid"], siteName=label,
        ))
    except OSError:
        raise HTTPException(500, "Could not save the connection on this computer.") from None


async def connect(request: Request) -> JSONResponse:
    body = await _body(request)
    base = _base_url(body.get("baseUrl"))
    mode, passport = _read_attempt(request, base)
    instance = await run_in_threadpool(_validate_and_save, base, mode, passport, body)
    response = JSONResponse({"id": instance}, headers=_NO_STORE)
    response.delete_cookie(_ATTEMPT_COOKIE, path=_ATTEMPT_PATH, httponly=True, samesite="strict")
    return response


async def sign_out(request: Request) -> JSONResponse:
    site = (await _body(request)).get("site")
    if not isinstance(site, str) or not site:
        raise HTTPException(400, "Choose a Moodle instance to sign out of.")
    try:
        await run_in_threadpool(sign_out_instance, site)
    except ValueError:
        raise HTTPException(404, "This Moodle instance is not configured.") from None
    except OSError:
        raise HTTPException(500, "Could not sign out on this computer.") from None
    return JSONResponse({"instances": await run_in_threadpool(list_instance_names)}, headers=_NO_STORE)
