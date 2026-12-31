# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
OpenAPI post-processing: fields that are read-only and sometimes left out of an answer.

drf-spectacular lists every read-only field as required. A field the server
drops for some callers (``ProjectDetail.owner_username``, admins only, UR-OW-1;
``Job.estimated_percent``, never for a worker, #857; the project card, never for
a connected computer, #859) must be optional, or a client built from the schema fails on the answer.
"""

OPTIONAL_READ_ONLY = {
    'ProjectDetail': ('owner_username', 'current_render', 'renders_total', 'last_activity'),
    'Job': ('estimated_percent',),
}


def make_optional(result, generator, request, public):
    """Take the listed fields out of their component's ``required`` list."""
    schemas = result.get('components', {}).get('schemas', {})
    for component, names in OPTIONAL_READ_ONLY.items():
        required = schemas.get(component, {}).get('required')
        if required:
            schemas[component]['required'] = [name for name in required if name not in names]
            if not schemas[component]['required']:
                del schemas[component]['required']
    return result
