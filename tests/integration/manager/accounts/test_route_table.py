# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-4: every route is in the table, and the table's callers are the ones the routes refuse the others."""
import re
import uuid

import pytest
from django.urls import get_resolver
from django.urls.resolvers import URLResolver
from rest_framework.test import APIClient

from sethlans_manager.parsers import FiniteJSONParser
from shared.blender_sources import PLATFORM_EXTENSIONS
from workers.models import Asset, Job
from workers.ownership import OWNER_LOOKUP, OwnedQuerysetMixin

from .helpers import client_token_client, make_user, sign_in
from .route_table import ROUTES

pytestmark = pytest.mark.django_db

_PARAM = re.compile(r'\(\?P<(\w+)>[^()]*\)')
_CONVERTED = re.compile(r'<\w+:(\w+)>')
SAMPLES = {
    'pk': '1', 'uuid': str(uuid.UUID(int=1)), 'version': '4.2.19', 'platform': sorted(PLATFORM_EXTENSIONS)[0],
    'series': '5.8', 'os': 'windows', 'index': '1', 'kind': 'animation', 'render_id': '1', 'picture_id': '1',
}
REFUSED = (401, 403)
# A caller with no sign-in is refused before the body's type matters, whichever type it is.
ANONYMOUS_REFUSED = (*REFUSED, 415)
# The view itself refuses, after it looked for the row of the URL: a worker other than the one of the URL, and a
# person at the output of a job (404 for somebody else's, 403 for their own).  The sample row does not exist.
BOUND_IN_THE_VIEW = {route: (*REFUSED, 404) for route in (
    ('heartbeat/<uuid>/yield-event/', 'POST'), ('jobs/<pk>/last-output/', 'GET'))}


FORMAT_SUFFIX = '\\.(?P<format>[a-z0-9]+)/?$'  # DRF's regex suffix routes
FORMAT_CONVERTER = '<drf_format_suffix:format>'  # ... and its converter form (the API root)


def _normalized(route):
    """``api/^jobs/(?P<pk>[^/.]+)/$`` -> ``jobs/<pk>/``; ``None`` for a ``.json``-style suffix route."""
    if route.startswith('^(?!'):
        return '<web-app>'
    if route.endswith((FORMAT_SUFFIX, FORMAT_CONVERTER)):
        return None
    route = _CONVERTED.sub(r'<\1>', _PARAM.sub(r'<\1>', route.replace('^', '').replace('$', '')))
    return route[len('api/'):] if route.startswith('api/') else route


def _walk(patterns, prefix=''):
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _walk(entry.url_patterns, prefix + str(entry.pattern))
        else:
            yield prefix + str(entry.pattern), entry.callback


def _methods(callback):
    actions = getattr(callback, 'actions', None)
    if actions is not None:
        return {method.upper() for method in actions} - {'HEAD', 'OPTIONS'}  # DRF adds HEAD at the first request
    cls = getattr(callback, 'view_class', None) or getattr(callback, 'cls', None)
    if cls is None:
        return {'GET'}
    return {m.upper() for m in cls.http_method_names if hasattr(cls, m) and m not in ('options', 'head')}


def served_routes():
    """``{(route, METHOD): callback}`` for every route of the URLconf."""
    found = {}
    for raw, callback in _walk(get_resolver().url_patterns):
        route = _normalized(raw)
        if route is not None:
            found.update({(route, method): callback for method in _methods(callback)})
    return found


def _url(route):
    path = re.sub(r'<(\w+)>', lambda match: SAMPLES.get(match.group(1), 'x'), route)
    return f'/api/{path}'


def test_every_route_is_in_the_table_and_the_table_has_no_stale_route():
    """UR-OW-4: a route missing from the table fails the build; so does a table row for a route that is gone."""
    served = set(served_routes())
    assert sorted(served - set(ROUTES)) == []
    assert sorted(set(ROUTES) - served) == []


def test_every_viewset_of_an_owned_model_applies_the_scope():
    """UR-OW-2: a viewset whose rows have an owner takes its queryset through ``visible_to``."""
    for (route, _), callback in sorted(served_routes().items()):
        cls = getattr(callback, 'cls', None)
        model = getattr(getattr(cls, 'queryset', None), 'model', None) or getattr(
            getattr(getattr(cls, 'serializer_class', None), 'Meta', None), 'model', None)
        if hasattr(callback, 'actions') and model in OWNER_LOOKUP:
            assert issubclass(cls, OwnedQuerysetMixin), f'{route}: {cls.__name__} does not apply the owner scope'


@pytest.mark.parametrize('model', sorted(OWNER_LOOKUP, key=lambda m: m.__name__), ids=lambda m: m.__name__)
def test_every_owner_lookup_reaches_a_user(model):
    """UR-OW-2: each path of the scope table is a real relation that ends at a user."""
    assert model.objects.filter(**{OWNER_LOOKUP[model]: make_user('x' + model.__name__.lower())}).count() == 0


@pytest.fixture
def callers(default_version):
    """The callers whose refusals the table fixes: no sign-in, a plain user, a worker and the two editors' tokens."""
    boss = make_user('boss', staff=True)
    return {
        'anonymous': APIClient(), 'person': sign_in(make_user('ann')),
        'unreal_person': sign_in(make_user('cy', may_send_unreal=True)),
        'blender': client_token_client(boss, 'blender'), 'unreal': client_token_client(boss, 'unreal'),
    }


def _refused_for(who):
    """The caller names the table refuses, given the row's allowed set; a user with the tick is a person too."""
    if 'anyone' in who:
        return []
    return [name for name, allowed in (('anonymous', False), ('person', 'person' in who),
                                       ('unreal_person', bool({'person', 'unreal_person'} & who)),
                                       ('blender', 'blender' in who), ('unreal', 'unreal' in who),
                                       ('worker', 'worker' in who)) if not allowed]


def _takes_json(callback):
    """Whether the view (or its action) reads JSON; a multipart-only route is sent multipart, so its permission is tested."""
    parsers = callback.initkwargs.get('parser_classes') or callback.cls.parser_classes
    return any(issubclass(parser, FiniteJSONParser) for parser in parsers)


def _call(client, method, route, callback):
    kind = 'json' if _takes_json(callback) else 'multipart'
    return getattr(client, method.lower())(_url(route), {}, format=kind)


def test_every_caller_the_table_leaves_out_is_refused(callers, worker_with_token):
    """UR-OW-4: for each route and method, a caller that is not in its row gets 401 or 403, and nothing changes."""
    callers['worker'] = worker_with_token[1]
    before = (Asset.objects.count(), Job.objects.count())
    failures, served = [], served_routes()
    for (route, method), who in sorted(ROUTES.items()):
        if route in ('media/<path>', '<web-app>'):
            continue
        for name in _refused_for(who):
            status = _call(callers[name], method, route, served[(route, method)]).status_code
            allowed = ANONYMOUS_REFUSED if name == 'anonymous' else REFUSED
            if status not in BOUND_IN_THE_VIEW.get((route, method), allowed):
                failures.append(f'{name} {method} {route}: {status}')
    assert not failures, '\n'.join(failures)
    assert (Asset.objects.count(), Job.objects.count()) == before
