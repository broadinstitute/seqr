import requests

from clickhouse_search.search import InvalidSearchException
from reference_data.models import GENOME_VERSION_GRCh38, GENOME_VERSION_LOOKUP
from seqr.utils.logging_utils import SeqrLogger
from seqr.utils.redis_utils import safe_redis_get_json, safe_redis_set_json
from seqr.views.utils.json_utils import _to_snake_case
from settings import VLM_CLIENT_ID, VLM_CLIENT_SECRET, VLM_AUTH_API

logger = SeqrLogger(__name__)

VLM_CREDENTIALS_BODY = {
    'client_id': VLM_CLIENT_ID,
    'client_secret': VLM_CLIENT_SECRET,
    'audience': f'{VLM_AUTH_API}api/v2/',
    'grant_type': 'client_credentials',
}

TOKEN_CACHE_KEY = 'VLM_TOKEN' # nosec
CLIENTS_CACHE_KEY = 'VLM_CLIENTS'
DETAIL_CLIENTS_CACHE_KEY = 'VLM_DETAIL_CLIENTS'

def vlm_lookup(user, chrom, pos, ref, alt, genome_version=None, **kwargs):
    headers = _get_auth0_headers()
    clients = _get_vlm_clients(headers, CLIENTS_CACHE_KEY, 'match_url')
    params = _get_vlm_params(chrom, pos, ref, alt, genome_version)

    results = {}
    for client_name, match_url in clients.items():
        logger.info(f'VLM match request to {client_name}', user, detail=params)
        try:
            response = requests.get(match_url, headers=headers, params=params, timeout=120)
            response.raise_for_status()
            response_json = response.json()
            results[client_name] = {
                meta['handoverType']['id']: {'url': meta['url'] or f"mailto:{meta['email']}", 'counts': {}}
                for meta in response_json['beaconHandovers']
            }
            for result in response_json['response']['resultSets']:
                parsed_id = result['id'].rsplit(' ', 1)
                count_type = parsed_id[-1]
                result_id =  parsed_id[0] if len(parsed_id) == 2 else next(iter(results[client_name].keys()))
                results[client_name][result_id]['counts'][count_type] = result['resultsCount']
        except Exception as e:
            logger.error(f'VLM {client_name} match error: {e}', user, detail=params)

    return results


def vlm_lookup_detail(user, node, chrom, pos, ref, alt, genome_version=None, **kwargs):
    headers = _get_auth0_headers()
    detail_url = _get_vlm_clients(headers, DETAIL_CLIENTS_CACHE_KEY, 'detail_url').get(node)
    if not detail_url:
        raise InvalidSearchException(f'VLM match details are not available for {node}')
    params = _get_vlm_params(chrom, pos, ref, alt, genome_version)

    logger.info(f'VLM detail request to {node}', user, detail=params)
    try:
        response = requests.get(detail_url, headers=headers, params=params, timeout=120)
        response.raise_for_status()
        return [_parse_detail_family(family) for family in _get_detail_families(response.json())]
    except Exception as e:
        logger.error(f'VLM {node} detail error: {e}', user, detail=params)
        raise InvalidSearchException(f'Unable to load VLM match details from {node}')


def _get_auth0_headers():
    token = _get_cached_auth0_response(
        TOKEN_CACHE_KEY, path='oauth/token', method='POST', data=VLM_CREDENTIALS_BODY,
        parse_response=lambda response_json: response_json.get('access_token'),
    )
    return {'Authorization': f'Bearer {token}'}


def _get_vlm_clients(headers, cache_key, url_field):
    return _get_cached_auth0_response(cache_key, path='api/v2/clients', headers=headers, params={
        'fields': 'client_id,name,client_metadata', 'is_global': 'false',
    }, parse_response=lambda clients: _parse_clients_response(clients, url_field))


def _get_vlm_params(chrom, pos, ref, alt, genome_version):
    genome_version = GENOME_VERSION_LOOKUP[genome_version or GENOME_VERSION_GRCh38]
    return {
        'assemblyId': genome_version, 'referenceName': chrom, 'start': pos, 'referenceBases': ref, 'alternateBases': alt,
    }


def _get_cached_auth0_response(cache_key, path, parse_response, method='GET', **kwargs):
    value = safe_redis_get_json(cache_key)
    if value and cache_key:
        return value

    response = requests.request(method, f'{VLM_AUTH_API}{path}', **kwargs)
    response.raise_for_status()
    value = parse_response(response.json())

    safe_redis_set_json(cache_key, value, expire=60*60*24)  # Cache for 24 hours
    return value

def _parse_clients_response(clients, url_field):
    return {
        client['name']: client['client_metadata'][url_field] for client in clients
        if client['client_id'] != VLM_CLIENT_ID and client.get('client_metadata', {}).get(url_field)
    }


def _snake_case_keys(value):
    if isinstance(value, dict):
        return {_to_snake_case(k): _snake_case_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_snake_case_keys(v) for v in value]
    return value


def _get_detail_families(response_json):
    return [
        result for result_set in _snake_case_keys(response_json)['response']['result_sets']
        for result in ([result_set] if 'proband' in result_set else result_set.get('results') or [])
    ]


def _parse_detail_family(family):
    persons = {
        person['individual_id']: person for person in (family.get('pedigree') or {}).get('persons') or []
        if person and person.get('individual_id')
    }
    return {
        'id': family.get('id'),
        'proband': _parse_detail_phenopacket(family.get('proband') or {}, persons),
        'relatives': [
            _parse_detail_phenopacket(relative, persons) for relative in family.get('relatives') or [] if relative
        ],
        'resources': _parse_detail_resources(family),
    }


def _parse_detail_phenopacket(phenopacket, persons):
    subject = phenopacket.get('subject') or {}
    person = persons.get(subject.get('id')) or {}
    return {
        'id': subject.get('id'),
        'sex': subject.get('sex'),
        'affectedStatus': person.get('affected_status'),
        'paternalId': person.get('paternal_id'),
        'maternalId': person.get('maternal_id'),
        'phenotypes': [
            {**(feature.get('type') or feature), **({'excluded': True} if feature.get('excluded') else {})}
            for feature in phenopacket.get('phenotypic_features') or [] if feature
        ],
        'interpretations': [
            _parse_detail_interpretation(interpretation)
            for interpretation in phenopacket.get('interpretations') or [] if interpretation
        ],
        'contactEmail': (phenopacket.get('meta_data') or {}).get('submitted_by'),
        'resources': _parse_detail_resources(phenopacket),
    }


def _parse_detail_interpretation(interpretation):
    diagnosis = interpretation.get('diagnosis') or {}
    return {
        'progressStatus': interpretation.get('progress_status'),
        'disease': diagnosis.get('disease') or None,
        'variants': [
            _parse_detail_variant(variant) for variant in diagnosis.get('genomic_interpretations') or [] if variant
        ],
    }


def _parse_detail_variant(variant):
    call = variant.get('call') or variant.get('variant_interpretation') or {}
    descriptor = call.get('variation_descriptor') or {}
    return {
        'interpretationStatus': variant.get('interpretation_status'),
        'allelicState': descriptor.get('allelic_state'),
    }


def _parse_detail_resources(family_or_phenopacket):
    return [{
        'name': resource.get('name'),
        'version': resource.get('version'),
        'namespacePrefix': resource.get('namespace_prefix'),
        'iriPrefix': resource.get('iri_prefix'),
    } for resource in (family_or_phenopacket.get('meta_data') or {}).get('resources') or [] if resource]
