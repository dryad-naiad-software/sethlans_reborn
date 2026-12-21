# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
URL configuration for sethlans_manager project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
# sethlans_manager/urls.py

from django.urls import path, include, re_path
from django.views.generic import TemplateView

# --- NEW: Import DRF Spectacular views ---
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from workers.views.media_files import media_file_view


urlpatterns = [
    # --- API documentation URLs ---
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/', include('workers.urls')),

    # Rendered files: the project's owner and admins only (UR-OW-6).
    re_path(r'^media/(?P<path>.*)$', media_file_view, name='media-file'),

    # SPA catch-all - serves the Angular index.html for any route not matched
    # above. Ordering is load-bearing: API, media, and static prefixes
    # are excluded so Django handles them normally.
    re_path(
        r'^(?!api/|media/|static/).*$',
        TemplateView.as_view(template_name='index.html'),
        name='web-app',
    ),
]
