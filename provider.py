"""Bounded JSON transport and the reasoning model's response contract."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


STRING = {'type': 'string'}
STRING_LIST = {'type': 'array', 'items': STRING}


def object_schema(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties),
            'additionalProperties': False}


class ProviderError(Exception):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configured_endpoint(url):
    """Accept only operator-selected HTTPS or explicit HTTP loopback endpoints."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except (TypeError, ValueError):
        raise ValueError('Configure a valid backend URL.') from None
    local = parts.hostname in ('127.0.0.1', '::1')
    if (not parts.hostname or parts.username is not None or parts.password is not None
            or parts.fragment or parts.query or port == 0
            or any(ord(char) < 33 or char == '\\' for char in url)
            or (parts.scheme != 'https' and not (local and parts.scheme == 'http'))):
        raise ValueError('Backends require HTTPS or HTTP on an explicit loopback IP.')
    return url


class JsonEndpoint:
    def __init__(self, token='', *, opener=None):
        self._token = token
        self._open = opener or build_opener(ProxyHandler({}), NoRedirects()).open

    def post(self, url, payload, *, timeout=120, limit=5_000_000):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self._token:
            headers['Authorization'] = f'Bearer {self._token}'
        request = Request(url, json.dumps(payload, ensure_ascii=False).encode(), headers, method='POST')
        try:
            with self._open(request, timeout=timeout) as response:
                body = response.read(limit + 1)
            if len(body) > limit:
                raise ProviderError('The backend response exceeded its size limit.')
            result = json.loads(body)
        except HTTPError as error:
            error.close()
            raise ProviderError(f'The configured backend returned HTTP {error.code}.') from None
        except (URLError, OSError, ValueError):
            raise ProviderError('The configured backend was unavailable or returned invalid JSON.') from None
        if not isinstance(result, dict):
            raise ProviderError('The configured backend must return a JSON object.')
        if self._token and self._token in body.decode('utf-8', errors='ignore'):
            raise ProviderError('The backend returned its credential in the response.')
        return result


def message_parts(response):
    if response.get('status') != 'completed':
        raise ProviderError('The reasoning request did not complete.')
    try:
        parts = [part for item in response['output'] if item.get('type') == 'message'
                 for part in item['content']]
        if any(not isinstance(part, dict) for part in parts):
            raise TypeError
    except (KeyError, TypeError, AttributeError):
        raise ProviderError('The reasoning response had an invalid message format.') from None
    if any(part.get('type') == 'refusal' for part in parts):
        raise ProviderError('The reasoning provider declined this request.')
    return [part for part in parts if part.get('type') == 'output_text' and isinstance(part.get('text'), str)]
