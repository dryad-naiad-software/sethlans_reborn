# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Numbers no finite float can hold and bodies nested too deeply are refused with
a 400, never a 500 (#650), and so is a body that is no object (#666): every body
is read by the manager's one parser, and only the upload routes take multipart.
"""
import pytest
from django.urls import URLPattern, get_resolver
from rest_framework.parsers import JSONParser

from sethlans_manager.parsers import FiniteJSONParser
from shared.finite_json import MAX_DEPTH
from workers.models import Job

pytestmark = pytest.mark.django_db

BIG_INTEGER = '1' + '0' * 400


@pytest.fixture
def job(asset):
    return Job.objects.create(asset=asset, name='json-numbers', output_file_pattern='o_####.png')


def _body(asset, extra):
    return f'{{"name": "numbers", "output_file_pattern": "o_####.png", "asset_id": {asset.pk}, {extra}}}'


@pytest.mark.parametrize('method, member', [
    ('post', '"asset_id": 1e999'),
    ('patch', '"asset_id": -1e999'),
    ('post', '"render_settings": {"any.key": -1e999}'),
    ('post', f'"render_settings": {{"any.key": {BIG_INTEGER}}}'),
], ids=['post-id', 'patch-id', 'post-setting', 'post-big-integer'])
def test_a_json_number_too_large_is_a_parse_error(admin_client, asset, job, method, member):
    """#650: the ordinary 400 parse error, on create and on update."""
    url = '/api/jobs/' if method == 'post' else f'/api/jobs/{job.pk}/'

    response = getattr(admin_client, method)(url, _body(asset, member), content_type='application/json')

    assert response.status_code == 400, response.content
    assert response.json()['detail'].startswith('JSON parse error - Out of range number: ')
    assert Job.objects.count() == 1


def test_a_view_that_names_its_parser_refuses_it_too(admin_client, job):
    """#650: an action with its own ``parser_classes``."""
    response = admin_client.post(f'/api/jobs/{job.pk}/priority/', '{"priority": 1e999}', content_type='application/json')

    assert response.status_code == 400, response.content
    assert response.json()['detail'].startswith('JSON parse error - ')


def test_a_large_finite_float_is_still_accepted(admin_client, asset):
    """#650: only numbers that overflow are refused."""
    response = admin_client.post('/api/jobs/', _body(asset, '"render_settings": {"any.key": 1e308}'),
                                 content_type='application/json')

    assert response.status_code == 201, response.content


def _nested(levels):
    return '[' * levels + ']' * levels


@pytest.mark.parametrize('member, levels_around, status', [
    ('"asset_id": {}', 1, 400),
    ('"render_settings": {{"any.key": {}}}', 2, 201),
], ids=['related-field', 'render-settings'])
def test_nesting_is_limited_for_every_field(admin_client, asset, member, levels_around, status):
    """#650: at the limit the field answers for itself; one level deeper is the parse error."""
    def post(levels):
        body = f'{{"name": "numbers", "output_file_pattern": "o_####.png", {member.format(_nested(levels))}'
        body += '}' if 'asset_id' in member else f', "asset_id": {asset.pk}}}'
        return admin_client.post('/api/jobs/', body, content_type='application/json')

    at_limit = post(MAX_DEPTH - levels_around)
    assert at_limit.status_code == status, at_limit.content
    assert b'JSON parse error' not in at_limit.content

    deeper = post(MAX_DEPTH - levels_around + 1)
    assert deeper.status_code == 400, deeper.content
    assert deeper.json()['detail'] == 'JSON parse error - nested too deeply'


def test_a_form_body_to_a_json_route_is_refused(admin_client, asset):
    """#650: a form body was a way past the parser (JSON text in a field, read by DRF itself)."""
    response = admin_client.post('/api/jobs/', {
        'name': 'numbers', 'asset_id': asset.pk, 'render_settings': '{"any.key": 1e999}',
    }, format='multipart')

    assert response.status_code == 415, response.content


def test_a_user_id_too_large_for_the_database_is_not_found(admin_client):
    """#650: the number in the URL; the first one past 64 bits ended in a 500 on SQLite."""
    response = admin_client.delete(f'/api/users/{2 ** 63}/')

    assert response.status_code == 404, response.content


@pytest.mark.parametrize('value', ['[]', '"text"'])
def test_render_settings_that_are_no_object_are_refused(admin_client, asset, value):
    """#650: an empty list was stored as it came, and a text ended in a 500."""
    response = admin_client.post('/api/jobs/', _body(asset, f'"render_settings": {value}'), content_type='application/json')

    assert response.status_code == 400, response.content
    assert response.json() == {'render_settings': ['The render settings must be an object.']}


def test_the_body_is_utf8_whatever_charset_the_request_names(client):
    """#650: a UTF-16 body is refused, also when the request says so."""
    response = client.generic('POST', '/api/enroll/', '{}'.encode('utf-16'), content_type='application/json; charset=utf-16')

    assert response.status_code == 400, response.content
    assert response.json()['detail'].startswith('JSON parse error - ')


@pytest.mark.parametrize('body', ['[]', '"text"', '5'])
@pytest.mark.parametrize('action', ['claim', 'yield-requeue'])
def test_a_worker_body_that_is_no_object_is_refused(worker_with_token, job, action, body):
    """#666: these views read keys straight from the body and ended in a 500."""
    response = worker_with_token[1].post(f'/api/jobs/{job.pk}/{action}/', body, content_type='application/json')

    assert response.status_code == 400, response.content
    assert response.json()['non_field_errors'][0].startswith('Invalid data. Expected a dictionary, but got ')


@pytest.mark.parametrize('action, status', [('claim', 400), ('yield-requeue', 409)])
def test_a_null_worker_body_answers_like_no_body(worker_with_token, job, action, status):
    """#666: ``null`` reaches the views as ``None`` and ended in a 500 too; the queued job stays as it is."""
    url, client = f'/api/jobs/{job.pk}/{action}/', worker_with_token[1]

    response = client.post(url, 'null', content_type='application/json')

    assert (response.status_code, response.json()) == (status, client.post(url).json())


def _views(patterns, prefix=''):
    for entry in patterns:
        if isinstance(entry, URLPattern):
            yield prefix + str(entry.pattern), entry.callback
        else:
            yield from _views(entry.url_patterns, prefix + str(entry.pattern))


#: The only routes that take anything but JSON (the assets view set's parsers cover all its routes).
UPLOAD_ROUTES = {
    'api/^assets/$', 'api/^assets/(?P<pk>[^/.]+)/$', 'api/^assets/(?P<pk>[^/.]+)/read-scene/$',
    'api/^assets/(?P<pk>[^/.]+)/scene/$', 'api/^jobs/(?P<pk>[^/.]+)/frames/$',
    'api/^jobs/(?P<pk>[^/.]+)/sound-result/$', 'api/^jobs/(?P<pk>[^/.]+)/upload_output/$',
}


@pytest.mark.parametrize('urlconf', ['sethlans_manager.urls', 'sethlans_manager.urls_loopback'])
def test_only_the_upload_routes_read_anything_but_the_managers_json(urlconf):
    """#650 guard: every other DRF view and action has the manager's JSON parser and no other."""
    seen, others = 0, set()
    for route, callback in _views(get_resolver(urlconf).url_patterns):
        view = getattr(callback, 'cls', None)
        if view is None:
            continue
        seen += 1
        # A router passes an @action's own parser_classes as an initkwarg.
        parsers = getattr(callback, 'initkwargs', {}).get('parser_classes', view.parser_classes)
        assert not [p for p in parsers if issubclass(p, JSONParser)], route
        if any(not issubclass(p, FiniteJSONParser) for p in parsers) and '(?P<format>' not in route:  # not the suffix twins
            others.add(route)

    assert seen
    assert others == (UPLOAD_ROUTES if urlconf == 'sethlans_manager.urls' else set())
