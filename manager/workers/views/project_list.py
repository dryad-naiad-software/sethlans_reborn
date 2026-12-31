# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Search, state filter, order and limit of the project list (#859).

Only for callers who get the project card (``shows_cards``): the list of a connected computer stays as it is.
Every order ends with the id, so a limited list is always the same one.
"""

from django.db.models.functions import Lower

from ..models import Project
from ..serializers.project_cards import CARDS_KEY, ProjectListQuerySerializer, shows_cards
from ..services.project_cards import cards_of

_BY_COLUMN = {
    'name': (Lower('name'), 'pk'), '-name': (Lower('name').desc(), 'pk'),
    'created_at': ('created_at', 'pk'), '-created_at': ('-created_at', 'pk'),
}


class ProjectListMixin:
    """``filter_queryset`` and the serializer context of ``ProjectViewSet``; put it before the generic view."""

    _cards = None

    def get_serializer_context(self):
        context = super().get_serializer_context()
        return context if self._cards is None else {**context, CARDS_KEY: self._cards}

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action != 'list' or not shows_cards(self.request):
            return queryset
        query = ProjectListQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        wanted = query.validated_data
        if wanted.get('search'):
            queryset = queryset.filter(name__icontains=wanted['search'])
        if wanted.get('ordering') in _BY_COLUMN:
            queryset = queryset.order_by(*_BY_COLUMN[wanted['ordering']])
        by_activity = wanted.get('ordering', '').endswith('last_activity')
        if by_activity or wanted.get('state'):
            return self._picked_by_card(queryset, wanted, by_activity)
        return queryset[:wanted['limit']] if 'limit' in wanted else queryset

    def _picked_by_card(self, queryset, wanted, by_activity):
        """The projects chosen by what their cards say, as a list; only those are read in full."""
        # Without the select_related and the summary of the full query, which only the chosen ones need.
        order = {pk: number for number, pk in enumerate(queryset.values_list('pk', flat=True))}
        projects = Project.objects.filter(pk__in=list(order)).only('pk', 'is_paused', 'created_at')
        self._cards = cards = cards_of(projects)
        chosen = sorted(cards, key=order.__getitem__)
        if wanted.get('state'):
            states = set(wanted['state'])
            chosen = [pk for pk in chosen if (cards[pk]['current_render'] or {}).get('state') in states]
        if by_activity:
            chosen.sort(key=str)
            chosen.sort(key=lambda pk: cards[pk]['last_activity'], reverse=wanted['ordering'].startswith('-'))
        chosen = chosen[:wanted.get('limit')]
        rows = {project.pk: project for project in queryset.filter(pk__in=chosen)}
        return [rows[pk] for pk in chosen if pk in rows]
