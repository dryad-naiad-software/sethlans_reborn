# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

from django.urls import include, path, register_converter
from rest_framework.routers import DefaultRouter

from .url_converters import (
    BlenderPlatformConverter, BlenderVersionConverter, UnrealOsConverter, UnrealSeriesConverter,
)
from .views.animation_videos import AnimationVideoViewSet
from .views.blender_addon import blender_addon_view
from .views.blender_builds import BlenderBuildArchiveView, BlenderBuildView
from .views.client_pairing import client_pairing_view
from .views.client_pairing_redeem import client_pairing_redeem_view
from .views.auth_new_project_mode import new_project_mode_view
from .views.auth_login_second_step import login_second_step_view
from .views.auth_password import own_password_view
from .views.auth_second_step import known_computer_view, second_step_view
from .views.auth_second_step_set_up import backup_codes_view, confirm_view, start_view, turn_off_view
from .views.account_settings import account_settings_view
from .views.client_tokens import ClientTokenViewSet
from .views.sign_up import sign_up_view
from .views.user_actions import approve_user_view, reject_user_view, reset_password_view, second_step_off_view
from .views.users import user_detail_view, users_view
from .views import (
    WorkerHeartbeatViewSet, JobViewSet, AnimationViewSet,
    AssetViewSet, ProjectViewSet, QueueSettingViewSet,
    TiledJobViewSet,
    SupportedBlenderVersionViewSet, dashboard_stats, farm_summary,
    csrf_view, login_view, logout_view, user_view,
    regenerate_enrollment_key_view, enroll_view,
    health_view, shutdown_view,
    FFmpegStatusView,
)
from .views.enrollment_key_notice import enrollment_key_notice_view
from .views.log_actions import ManagerLogView
from .views.manager_defaults import manager_defaults_view
from .views.manager_summary import manager_summary_view
from .views.notifications import NotificationViewSet
from .views.render_history import render_history
from .views.sequence_discoveries import SequenceDiscoveryViewSet
from .views.sequence_submissions import SequenceSubmissionViewSet
from .views.sethlans_share import SethlansShareView
from .views.unreal_plugin import UnrealPluginDownloadView, UnrealPluginListView

# BS-MGR-12: only a full version and the six platform ids reach the views.
register_converter(BlenderVersionConverter, 'blender_version')
register_converter(BlenderPlatformConverter, 'blender_platform')
register_converter(UnrealSeriesConverter, 'unreal_series')
register_converter(UnrealOsConverter, 'unreal_os')

# Create a router instance
router = DefaultRouter()
# Register your ViewSets with the router.
router.register(r'projects', ProjectViewSet, basename='project')
router.register(r'jobs', JobViewSet, basename='job')
router.register(r'heartbeat', WorkerHeartbeatViewSet, basename='heartbeat')
router.register(r'animations', AnimationViewSet, basename='animation')
router.register(r'animation-videos', AnimationVideoViewSet, basename='animation-video')
router.register(r'assets', AssetViewSet, basename='asset')
router.register(r'tiled-jobs', TiledJobViewSet, basename='tiledjob')
router.register(r'queue-settings', QueueSettingViewSet, basename='queuesetting')
router.register(r'supported-versions', SupportedBlenderVersionViewSet, basename='supportedversion')
router.register(r'sequence-discoveries', SequenceDiscoveryViewSet, basename='sequence-discovery')
router.register(r'sequence-submissions', SequenceSubmissionViewSet, basename='sequence-submission')
# Connected computers of the editor plug-ins (Blender add-on BA-MGR-7, -8).
router.register(r'client-tokens', ClientTokenViewSet, basename='client-token')
# Alerts of the worker watch and the heartbeat (worker management WM-AL-4).
router.register(r'notifications', NotificationViewSet, basename='notification')

urlpatterns = [
    path('stats/', dashboard_stats, name='dashboard-stats'),
    path('farm-summary/', farm_summary, name='farm-summary'),
    path('render-history/', render_history, name='render-history'),
    # System endpoints
    path('health/', health_view, name='health'),
    path('system/shutdown/', shutdown_view, name='system-shutdown'),
    # FFmpeg / video-assembly status (role-aware payload).
    path(
        'ffmpeg-status/',
        FFmpegStatusView.as_view(),
        name='ffmpeg-status',
    ),
    # Auth endpoints
    path('auth/csrf/', csrf_view, name='auth-csrf'),
    path('auth/login/', login_view, name='auth-login'),
    path('auth/login/second-step/', login_second_step_view, name='auth-login-second-step'),
    path('auth/logout/', logout_view, name='auth-logout'),
    path('auth/user/', user_view, name='auth-user'),
    path('auth/password/', own_password_view, name='auth-password'),
    path('auth/second-step/', second_step_view, name='auth-second-step'),
    path('auth/second-step/start/', start_view, name='auth-second-step-start'),
    path('auth/second-step/confirm/', confirm_view, name='auth-second-step-confirm'),
    path('auth/second-step/backup-codes/', backup_codes_view, name='auth-second-step-backup-codes'),
    path('auth/second-step/off/', turn_off_view, name='auth-second-step-off'),
    path('auth/second-step/computers/<int:pk>/', known_computer_view, name='auth-second-step-computer'),
    path('auth/new-project-mode/', new_project_mode_view, name='auth-new-project-mode'),
    path('auth/signup/', sign_up_view, name='auth-signup'),
    # Managing accounts (admin session only)
    path('users/', users_view, name='users'),
    path('users/<int:pk>/', user_detail_view, name='user-detail'),
    path('users/<int:pk>/approve/', approve_user_view, name='user-approve'),
    path('users/<int:pk>/reject/', reject_user_view, name='user-reject'),
    path('users/<int:pk>/reset-password/', reset_password_view, name='user-reset-password'),
    path('users/<int:pk>/second-step-off/', second_step_off_view, name='user-second-step-off'),
    path('account-settings/', account_settings_view, name='account-settings'),
    path(
        'auth/regenerate_enrollment_key/',
        regenerate_enrollment_key_view,
        name='auth-regenerate-enrollment-key',
    ),
    path(
        'auth/enrollment_key_notice/',
        enrollment_key_notice_view,
        name='auth-enrollment-key-notice',
    ),
    # Worker enrollment endpoint (HMAC-bootstrapped)
    path('enroll/', enroll_view, name='enroll'),
    # Manager defaults (FR-MA1) — a worker's token (WorkerTokenAuthentication)
    path(
        'manager-defaults/',
        manager_defaults_view,
        name='manager-defaults',
    ),
    # Admin-side manager summary (post-setup; replaces the old
    # setup_summary_view access path after completion).
    path(
        'manager/summary/',
        manager_summary_view,
        name='manager-summary',
    ),
    path('manager-log/', ManagerLogView.as_view(), name='manager-log'),
    # The manager's Sethlans share setting (Unreal FR-MS-2).
    path('sethlans-share/', SethlansShareView.as_view(), name='sethlans-share'),
    # Cached Blender builds for enrolled workers (BS-MGR-10, BS-MGR-11).
    path(
        'blender-builds/<blender_version:version>/<blender_platform:platform>/',
        BlenderBuildView.as_view(),
        name='blender-build',
    ),
    path(
        'blender-builds/<blender_version:version>/<blender_platform:platform>/archive/',
        BlenderBuildArchiveView.as_view(),
        name='blender-build-archive',
    ),
    # Editor plug-in pairing (Blender add-on BA-MGR-3, -4).
    path('client-pairing/', client_pairing_view, name='client-pairing'),
    path('client-pairing/redeem/', client_pairing_redeem_view, name='client-pairing-redeem'),
    # The Blender add-on zip, built from the shipped source (BA-MGR-9).
    path('blender-addon/', blender_addon_view, name='blender-addon'),
    # The Unreal plugin zips, assembled from the shipped source and a pinned build (UP-MGR-7, -8).
    path('unreal-plugin/', UnrealPluginListView.as_view(), name='unreal-plugin'),
    path('unreal-plugin/<unreal_series:series>/<unreal_os:os>/', UnrealPluginDownloadView.as_view(),
         name='unreal-plugin-download'),
    # Include all router URLs at the root of /api/
    path('', include(router.urls)),
]
