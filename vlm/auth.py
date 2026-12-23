from aiohttp import web, ClientSession
import jwt
import logging
import os
from urllib.parse import quote

logger = logging.getLogger(__name__)

VLM_AUTH_API = 'https://vlm-auth.us.auth0.com/'

VLM_CLIENT_ID = os.environ.get('VLM_CLIENT_ID', 'unknown_client_id')
VLM_CLIENT_SECRET = os.environ.get('VLM_CLIENT_SECRET', 'unknown_client_secret')
VLM_CREDENTIALS_BODY = {
    'client_id': VLM_CLIENT_ID,
    'client_secret': VLM_CLIENT_SECRET,
    'audience': f'{VLM_AUTH_API}api/v2/',
    'grant_type': 'client_credentials',
}

async def authenticate(request: web.Request):
    try:
        scheme, token = request.headers.get('Authorization', '').strip().split(' ')
    except ValueError:
        raise web.HTTPForbidden(reason='Invalid authorization header')
    if scheme.lower() != 'bearer':
        raise web.HTTPForbidden(reason='Invalid token scheme')

    try:
        signing_key = await _get_signing_key(token)
        decoded = jwt.decode(
            token, signing_key, algorithms=['RS256'], issuer=VLM_AUTH_API,
            options={'verify_aud': False, 'require': ['azp']}, leeway=30,
        )
    except jwt.InvalidTokenError as e:
        raise web.HTTPForbidden(reason=f'Invalid token: {e}')

    client_id = decoded['azp']
    client_info = await _get_valid_vlm_client_info(client_id)
    client_name = client_info.get('name', client_id)
    logger.info(f'Received match request from {client_name}: {request.query_string}')

    audience = decoded.get('aud')
    if VLM_CREDENTIALS_BODY['audience'] not in (audience if isinstance(audience, list) else [audience]):
        logger.warning(f'Unexpected audience from {client_name}: {audience}')


async def _get_signing_key(token: str):
    key_id = jwt.get_unverified_header(token).get('kid')
    async with ClientSession(VLM_AUTH_API) as session:
        async with session.get('/.well-known/jwks.json') as resp:
            jwks = await _get_success_json(resp, 'Signing Key Error')
    try:
        return jwt.PyJWKSet.from_dict(jwks)[key_id].key
    except KeyError:
        raise jwt.InvalidTokenError('Unknown signing key')


async def _get_valid_vlm_client_info(client_id: str) -> dict:
    async with ClientSession(VLM_AUTH_API) as session:
        async with session.post('/oauth/token', json=VLM_CREDENTIALS_BODY) as resp:
            token = (await _get_success_json(resp, 'Credential Check Error')).get('access_token')

        headers = {'Authorization': f'Bearer {token}'}
        async with session.get(f'/api/v2/clients/{quote(client_id, safe="")}', headers=headers) as resp:
            return await _get_success_json(resp, f'Invalid Client ID {client_id}')

async def _get_success_json(resp, error_title) -> dict:
    json = await resp.json()
    if resp.status != 200:
        logger.error(f'{error_title}: {resp.status} - {json or resp.reason}')
        raise web.HTTPForbidden(reason=error_title)
    return json
