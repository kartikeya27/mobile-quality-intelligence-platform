"""Opt-in Keycloak browser pilot; exchanges a verified ID token for an MQI session."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from .identity_policy import configured_links

import jwt
from fastapi import HTTPException, Request as BrowserRequest
from fastapi.responses import RedirectResponse

FLOW_COOKIE = 'mqi_stage_oidc_flow'
FLOW_PATH = '/api/auth/oidc'
FLOW_SECONDS = 300
FLOW_ISSUER = 'mqi-oidc-flow'
FLOW_AUDIENCE = 'mqi-oidc-callback'


@dataclass(frozen=True)
class Settings:
    issuer: str
    backchannel: str
    callback: str
    client_id: str
    secret: str
    links: dict
    secure: bool

    @classmethod
    def load(cls, secure_cookie):
        if os.getenv('MQI_OIDC_ENABLED', '0') != '1':
            return None
        import cryptography  # noqa: F401 - fail at startup if RSA support is absent
        issuer = os.environ['MQI_OIDC_ISSUER'].rstrip('/')
        backchannel = os.getenv('MQI_OIDC_BACKCHANNEL', issuer).rstrip('/')
        callback = os.environ['MQI_OIDC_CALLBACK']
        client = os.environ['MQI_OIDC_CLIENT_ID']
        secret = os.environ['MQI_OIDC_CLIENT_SECRET']
        local = os.getenv('MQI_OIDC_LOCAL_PILOT', '0') == '1'
        for value in (issuer, backchannel, callback):
            p = urlsplit(value)
            if not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError('Invalid OIDC URL')
            if p.scheme != 'https' and not (local and p.scheme == 'http' and p.hostname in ('localhost','127.0.0.1','host.docker.internal','keycloak')):
                raise ValueError('HTTPS required outside local pilot')
        if urlsplit(callback).path != FLOW_PATH + '/callback':
            raise ValueError('OIDC callback path must be /api/auth/oidc/callback')
        if urlsplit(issuer).path != urlsplit(backchannel).path or '/realms/' not in urlsplit(issuer).path:
            raise ValueError('Issuer and backchannel must use the same realm path')
        if not secure_cookie and not local:
            raise ValueError('Secure cookies required outside local pilot')
        if not client or len(secret) < 32:
            raise ValueError('Configure confidential OIDC client credentials')
        links = configured_links()
        if not links:
            raise ValueError('Explicit subject-to-MQI-ID mapping required')
        return cls(issuer, backchannel, callback, client, secret, links, secure_cookie)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(url, data=None, headers=None):
    req = Request(url, data=data, headers=headers or {'Accept':'application/json'})
    with build_opener(NoRedirect()).open(req, timeout=8) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('OIDC response exceeds limit')
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError('Invalid OIDC response')
    return obj


def verified_claims(token, config, required):
    if not isinstance(token, str) or len(token) > 32768:
        raise ValueError('Invalid ID token')
    header = jwt.get_unverified_header(token)
    if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
        raise ValueError('Unexpected signing algorithm or missing key ID')
    jwks = get_json(config.backchannel + '/protocol/openid-connect/certs')
    keys = [k for k in jwks['keys'] if k.get('kid') == header['kid'] and k.get('kty') == 'RSA' and k.get('use','sig') == 'sig' and k.get('alg','RS256') == 'RS256']
    if len(keys) != 1:
        raise ValueError('Signing key unavailable or ambiguous')
    public_key = jwt.PyJWK.from_dict(keys[0], algorithm='RS256').key
    if public_key.key_size < 2048:
        raise ValueError('RSA signing key too small')
    claims = jwt.decode(token, public_key, algorithms=['RS256'], issuer=config.issuer,
                        audience=config.client_id, options={'require':required})
    aud = claims['aud']
    if ('azp' in claims and claims['azp'] != config.client_id) or (isinstance(aud,list) and len(aud)>1 and claims.get('azp') != config.client_id):
        raise ValueError('Invalid authorized party')
    return claims


def verify_id_token(token, config, nonce):
    from .backchannel import opaque
    claims = verified_claims(token, config, ['iss','aud','sub','exp','iat','nonce','sid'])
    if not opaque(claims['sid']) or 'events' in claims:
        raise ValueError('Invalid ID token session binding')
    if not isinstance(claims['nonce'],str) or not hmac.compare_digest(claims['nonce'], nonce):
        raise ValueError('Invalid nonce')
    if not isinstance(claims['sub'],str) or claims['sub'] not in config.links:
        raise ValueError('Unlinked identity')
    amr = claims.get('amr')
    if not isinstance(amr, list) or not all(isinstance(x, str) for x in amr) or not {'pwd', 'otp'} <= set(amr):
        raise ValueError('Required authentication methods absent')
    return claims


def logout_url(config):
    # Fixed, validated configuration only; no user-controlled redirect or ID token.
    return config.issuer + '/protocol/openid-connect/logout?' + urlencode({
        'client_id': config.client_id,
        'post_logout_redirect_uri': config.callback.removesuffix(FLOW_PATH + '/callback') + '/',
    })


def install_oidc(router, config, signing_key, create_session):
    @router.get('/oidc/config')
    def oidc_config():
        from fastapi.responses import JSONResponse
        return JSONResponse({'enabled': config is not None, 'mfa_required': config is not None}, headers={'Cache-Control':'no-store'})

    if config is None:
        return

    @router.get('/oidc/start')
    def start():
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        now = int(time.time())
        flow = jwt.encode({'state':state,'nonce':nonce,'verifier':verifier,'iat':now,'exp':now+FLOW_SECONDS,'iss':FLOW_ISSUER,'aud':FLOW_AUDIENCE}, signing_key, algorithm='HS256')
        url = config.issuer + '/protocol/openid-connect/auth?' + urlencode({'client_id':config.client_id,'redirect_uri':config.callback,'response_type':'code','scope':'openid','prompt':'login','state':state,'nonce':nonce,'code_challenge':challenge,'code_challenge_method':'S256'})
        response = RedirectResponse(url, status_code=303, headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
        response.set_cookie(FLOW_COOKIE, flow, max_age=FLOW_SECONDS, httponly=True, secure=config.secure, samesite='lax', path=FLOW_PATH)
        return response

    @router.get('/oidc/callback')
    def callback(request: BrowserRequest):
        # Only fixed local redirects; no tokens or code in the redirect target.
        response = RedirectResponse('/', status_code=303, headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
        stage = 'callback_parameters'
        try:
            q = request.query_params
            code, state = q.get('code',''), q.get('state','')
            flow = request.cookies.get(FLOW_COOKIE,'')
            if q.get('error') or len(q.getlist('code')) != 1 or len(q.getlist('state')) != 1 or not code or len(code)>4096 or not state or len(state)>128 or not flow or len(flow)>4096:
                raise ValueError('Invalid callback')
            stage = 'flow_cookie_validation'
            claims = jwt.decode(flow, signing_key, algorithms=['HS256'], issuer=FLOW_ISSUER, audience=FLOW_AUDIENCE, options={'require':['state','nonce','verifier','iat','exp','iss','aud']})
            stage = 'state_validation'
            if not hmac.compare_digest(claims['state'],state):
                raise ValueError('Invalid state')
            # Keycloak may provide the authorization-response issuer.
            stage = 'response_issuer_validation'
            if q.get('iss',config.issuer) != config.issuer:
                raise ValueError('Invalid response issuer')
            data = urlencode({'grant_type':'authorization_code','client_id':config.client_id,'client_secret':config.secret,'code':code,'redirect_uri':config.callback,'code_verifier':claims['verifier']}).encode()
            stage = 'token_exchange'
            tokens = get_json(config.backchannel + '/protocol/openid-connect/token', data, {'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
            stage = 'id_token_validation'
            verified = verify_id_token(tokens['id_token'],config,claims['nonce'])
            stage = 'token_lifetime'
            lifetime = min(900, int(verified['exp']) - int(time.time()))
            if lifetime <= 0:
                raise ValueError('Expired ID token')
            stage = 'mqi_session_creation'
            create_session(response, config.links[verified['sub']], lifetime, verified)
        except Exception as exc:
            import logging
            logging.getLogger('uvicorn.error').warning(
                'MQI OIDC FAILURE stage=%s type=%s status=%s',
                stage, type(exc).__name__,
                getattr(exc, 'code',
                    getattr(exc, 'status_code', None)))
            # Do not echo credentials, provider responses or callback codes.
            response = RedirectResponse('/?sso=failed',status_code=303,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
        response.delete_cookie(FLOW_COOKIE, path=FLOW_PATH, httponly=True, secure=config.secure, samesite='lax')
        return response
