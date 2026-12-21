# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Custom permission classes for the Sethlans manager API.

- IsAdmin: admins (``roles.is_admin``; Angular UI).
- IsPerson: admins and approved users (``roles.is_person``).
- IsWorker: token-authenticated worker agents.
- IsAcceptedWorker: a worker token whose worker an admin accepted (WM-GATE-1;
  a disabled worker still passes).
- NotPendingWorker: anyone authenticated except a worker waiting for approval.
- IsAdminOrWorkerReadOnly: full access for admins, read-only for accepted workers.
- IsPersonOrWorkerReadOnly: full access for persons (admins and users), read-only for accepted workers.
- IsAdminNotWorker: admins (``roles.is_admin``) that are not worker agents (issue #220).
- IsAdminSession: IsAdminNotWorker, and only for a caller authenticated by a session (WM-ADM-1).
- HeartbeatViewSetPermission: viewset-level permission for the heartbeat
  viewset (``list`` admin-only, everything else authenticated).
- IsAuthenticatedNonWorker: any authenticated caller except a worker agent.
"""

from rest_framework.authentication import SessionAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.permissions import (
    BasePermission,
    IsAuthenticated,
    SAFE_METHODS,
)

from . import roles
from .constants_worker import WorkerApproval


class IsAdmin(BasePermission):
    """
    Grants access to admins: active staff users that are not worker agents
    (``roles.is_admin``, UR-AC-2).
    """

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and roles.is_admin(request.user)
        )


class IsPerson(BasePermission):
    """An admin or an approved user (``roles.is_person``), never a worker agent."""

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and roles.is_person(request.user))


class IsWorker(BasePermission):
    """
    Grants access to token-authenticated worker agents.

    Checks that the request uses token auth AND that the user has a
    linked worker_profile (i.e., the token belongs to a worker user,
    not an admin who happens to have a token).
    """

    def has_permission(self, request, view):
        return (
            isinstance(request.auth, Token)
            and hasattr(request.user, 'worker_profile')
        )


class IsAcceptedWorker(BasePermission):
    """
    A token-authenticated worker whose approval is ``accepted`` (WM-GATE-1).

    A disabled worker still passes: it needs ``GET jobs/<id>/`` and the like
    so its existing stop path works.  A worker waiting for approval does not.
    """

    def has_permission(self, request, view):
        return bool(
            IsWorker().has_permission(request, view)
            and request.user.worker_profile.approval == WorkerApproval.ACCEPTED
        )


class NotPendingWorker(BasePermission):
    """
    Anyone but a worker that waits for approval (WM-GATE-1).

    Composed with the endpoint's own class (``IsAuthenticated``) for the
    endpoints admin sessions read too.
    """

    def has_permission(self, request, view):
        worker = getattr(request.user, 'worker_profile', None)
        return worker is None or worker.approval != WorkerApproval.PENDING


class IsAdminOrWorkerReadOnly(BasePermission):
    """
    Full access for admin users; read-only access for accepted worker agents.
    """

    def has_permission(self, request, view):
        if IsAdmin().has_permission(request, view):
            return True
        if request.method in SAFE_METHODS:
            return IsAcceptedWorker().has_permission(request, view)
        return False


class IsPersonOrWorkerReadOnly(BasePermission):
    """
    Full access for persons (admins and approved users; the owner scope narrows
    what a user reaches, UR-OW-2); read-only access for accepted worker agents.
    """

    def has_permission(self, request, view):
        if IsPerson().has_permission(request, view):
            return True
        if request.method in SAFE_METHODS:
            return IsAcceptedWorker().has_permission(request, view)
        return False


def is_worker_caller(request):
    """Return True if the caller is a worker agent.

    A worker ``Token`` authenticates as its worker ``User``, which
    carries ``worker_profile``; checking the user therefore covers both
    "caller is a worker user" and "caller used a worker Token".  The
    explicit token check guards the (unexpected) case of a Token whose
    user differs from ``request.user``.
    """
    if hasattr(request.user, 'worker_profile'):
        return True
    token = request.auth
    if isinstance(token, Token):
        return hasattr(token.user, 'worker_profile')
    return False


class IsAdminNotWorker(BasePermission):
    """
    Admins only, never a worker agent (issue #220).

    ``IsAdmin`` already judges through ``roles.is_admin`` (a worker's service
    user is never an admin).  Worker-credential operations (token revoke/rotate,
    the worker listing) also reject any caller linked to a ``Worker`` row, so a
    worker account that somehow became staff still cannot manage other workers'
    credentials.
    """

    def has_permission(self, request, view):
        return (
            bool(IsAdmin().has_permission(request, view))
            and not is_worker_caller(request)
        )


class IsAdminSession(IsAdminNotWorker):
    """
    A staff user authenticated by a session, and by nothing else (WM-ADM-1).

    A request authenticated by ``TokenAuthentication`` (or a client token)
    skips the CSRF check of session authentication, so a staff user's own
    token must not reach the admin actions of the worker pages or the
    enrollment key.  The session is required positively: only a
    ``SessionAuthentication`` that succeeded passes.  Anonymous callers
    stay 401 (no authenticator), token callers are refused.
    """

    def has_permission(self, request, view):
        return (
            isinstance(request.successful_authenticator, SessionAuthentication)
            and super().has_permission(request, view)
        )


class HeartbeatViewSetPermission(BasePermission):
    """
    Viewset-level permission for ``WorkerHeartbeatViewSet``.

    ``destroy`` (Remove, WM-ADM-1) is admin-only too.  ``list`` (``GET /api/heartbeat/``) exposes every worker's IP, OS,
    UI URL, UI cert fingerprint and schedule, so both are admin-session-only
    (``IsAdminSession``).  Every other action needs an authenticated
    caller; ``create`` and ``yield-event`` then bind to the caller's own
    worker in the view, and the token actions declare their own
    ``permission_classes`` on ``@action``.

    Declared as a class-level ``permission_classes`` entry because the
    viewset must not override ``get_permissions`` (AC-21a, see
    ``tests/integration/manager/test_enroll_rotation.py``).
    """

    ADMIN_ACTIONS = frozenset({'list', 'destroy'})

    def has_permission(self, request, view):
        if getattr(view, 'action', None) in self.ADMIN_ACTIONS:
            return IsAdminSession().has_permission(request, view)
        return IsAuthenticated().has_permission(request, view)


class IsAuthenticatedNonWorker(BasePermission):
    """
    Any authenticated caller that is not a worker agent (Unreal FR-MS-2).

    Used for ``GET /api/sethlans-share/``: the share root is not secret on
    the LAN-only farm, but workers never take a share path from the
    manager, so a worker token gets 403.
    """

    def has_permission(self, request, view):
        return (
            bool(IsAuthenticated().has_permission(request, view))
            and not is_worker_caller(request)
        )
