# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Two users, one farm: the accounts workflow with a real manager, worker and Blender.

Guards UR-SI-5, UR-SI-1, UR-SI-3, UR-SI-4, UR-MG-2, UR-MG-3, UR-MG-5, UR-MG-6, UR-OW-2, UR-OW-3,
UR-OW-6, UR-OW-7, UR-DO-3, UR-DO-4, UR-FS-1 and UR-WEB-5.

Steps, named by their acceptance ID (AC-n): AC-1 a signed-up user is approved, renders a scene
and downloads the result; AC-2 a second user finds nothing of it; AC-4 no Unreal work without the
tick (API level); AC-3 the admin sees both, and deleting the first account moves its project.
"""

from tests.e2e import accounts_client as web
from tests.e2e.core_workflows_harness import FAST_RENDER_SETTINGS, TEST_SCENE, CoreWorkflowsHarness
from tests.e2e.helpers import poll_for_completion, verify_image_output
from tests.e2e.process_manager import ADMIN_PASSWORD, ADMIN_USERNAME

ANN_PASSWORD = "Plum-Harbor-Lantern-4471"
BOB_TEMP = "Temporary-Orchard-Gate-8820"
BOB_PASSWORD = "Granite-Meadow-Ribbon-3309"
UNREAL_BUILD = "5.8.4-58902052"


def pending_alert(admin):
    """The sign-up alert row of ``ann.a`` on the admin's bell, or ``None``."""
    rows = web.results(admin.get("/api/notifications/"))
    return next((row for row in rows if row["kind"] == "user_pending" and row["user_name"] == "ann.a"), None)


UNREAL_CALLS = (  # what a user without the tick is refused, each by its own route (UR-DO-4)
    ("an Unreal pairing code", "post", "/api/client-pairing/", {"client_kind": "unreal"}),
    ("an Unreal project", "post", "/api/projects/",
     {"name": "Bob Unreal 2", "renderer": "UNREAL", "engine_build": UNREAL_BUILD}),
    ("a sequence submission", "post", "/api/sequence-submissions/", {}),
    ("the share", "get", "/api/sethlans-share/", None),
)


class TestTwoUsersOneFarm(CoreWorkflowsHarness):
    """The accounts workflow end to end (AC-1 to AC-4), in one farm."""

    def _new_client(self):
        return web.WebClient(self.base_url, self.manager_env)

    def test_two_users_one_farm(self):
        """The requirement list in the module docstring: AC-1 to AC-4 with one real render."""
        admin = self._new_client()
        admin.sign_in(ADMIN_USERNAME, ADMIN_PASSWORD)
        ann = self._ac1_sign_up_approve_render(admin)
        bob = self._ac2_second_user_sees_nothing(admin, ann)
        self._ac4_no_unreal_without_tick(admin, bob)
        self._ac3_admin_sees_both_and_delete_moves(admin, ann)

    # AC-1 ----------------------------------------------------------------------------------------
    def _ac1_sign_up_approve_render(self, admin):
        settings = admin.request("PUT", "/api/account-settings/", json={
            "signup_enabled": True, "signup_needs_approval": True, "user_scene_limit_gb": None})
        assert settings.status_code == 200, settings.text

        anon = self._new_client()
        state = anon.get("/api/auth/signup/").json()
        assert state == {"enabled": True, "needs_approval": True}, f"AC-1 sign-up state: {state}"
        signed = anon.post("/api/auth/signup/", {"username": "ann.a", "password": ANN_PASSWORD})
        assert signed.status_code == 201 and signed.json() == {"state": "pending"}, f"AC-1: {signed.text}"
        refused = anon.login("ann.a", ANN_PASSWORD)
        assert refused.status_code == 403 and refused.json()["code"] == "waiting_for_approval", f"AC-1: {refused.text}"

        alert = pending_alert(admin)  # the bell, before the approval
        assert alert and alert["acknowledged_at"] is None, f"AC-1: no unread user_pending alert: {alert}"
        rows = web.results(admin.get("/api/users/"))
        ann_row = next(row for row in rows if row["username"] == "ann.a")
        assert ann_row["state"] == "pending", ann_row
        approved = admin.post(f"/api/users/{ann_row['id']}/approve/")
        assert approved.status_code == 200, f"AC-1 approve: {approved.status_code} {approved.text}"
        assert pending_alert(admin)["acknowledged_at"], "AC-1: the alert is still unread after the approval"
        self.ann_id = ann_row["id"]

        ann = self._new_client()
        assert ann.sign_in("ann.a", ANN_PASSWORD).get("is_admin") is False, "AC-1: a signed-up user is not an admin"
        project = ann.post("/api/projects/", {"name": "Ann's project"})
        assert project.status_code == 201, project.text
        self.ann_project = project.json()["id"]
        uploaded = ann.upload_scene(self.ann_project, "test_scene.blend", TEST_SCENE)
        assert uploaded.status_code == 201, f"AC-1 upload: {uploaded.status_code} {uploaded.text}"
        assert uploaded.json()["scene_status"] == "ready", f"AC-1: the scene read: {uploaded.json()}"
        self.ann_asset = uploaded.json()["id"]

        job_body = {"name": "Ann's render", "asset_id": self.ann_asset, "output_file_pattern": "renders/ann_####.png",
                    "start_frame": 1, "end_frame": 1, "render_engine": "CYCLES", "render_device": "CPU",
                    "render_settings": FAST_RENDER_SETTINGS}
        too_high = ann.post("/api/jobs/", {**job_body, "priority": 2})
        assert too_high.status_code == 400 and "priority" in too_high.json(), f"AC-1: High: {too_high.text}"
        created = ann.post("/api/jobs/", {**job_body, "priority": 0})  # Low
        assert created.status_code == 201, created.text
        self.ann_job = created.json()["id"]
        result = poll_for_completion(ann.session, f"{self.base_url}/api/jobs/{self.ann_job}/", timeout=1200)
        assert result["status"] == "DONE", f"AC-1: {result['status']} {result.get('error_message')}"
        verify_image_output(ann.session, result["output_file"], self.base_url)  # downloaded without an admin
        self.ann_output = result["output_file"]
        for field in ("assigned_worker", "assigned_worker_hostname", "assigned_worker_name"):  # UR-OW-7
            assert result[field] is None, f"AC-1: Ann's own job shows {field}"
        return ann

    # AC-2 ----------------------------------------------------------------------------------------
    def _ac2_second_user_sees_nothing(self, admin, ann):
        created = admin.post("/api/users/", {"username": "bob.b", "password": BOB_TEMP})
        assert created.status_code == 201 and created.json()["state"] == "active", created.text
        self.bob_id = created.json()["id"]
        bob = self._new_client()
        assert bob.sign_in("bob.b", BOB_TEMP)["must_change_password"] is True
        blocked = bob.get("/api/projects/")
        assert blocked.status_code == 403 and blocked.json()["code"] == "password_change_required", blocked.text
        changed = bob.post("/api/auth/password/", {"current_password": BOB_TEMP, "new_password": BOB_PASSWORD})
        assert changed.status_code == 204, f"AC-2 password change: {changed.status_code} {changed.text}"

        # Controls: Ann sees and uses her own. The admin's harness project and scene exist too, so Bob's
        # empty lists mean "nothing of anyone else's", not "nothing on the farm".
        for name, own in (("projects", self.ann_project), ("assets", self.ann_asset), ("jobs", self.ann_job)):
            assert own in [row["id"] for row in web.results(ann.get(f"/api/{name}/"))], f"AC-2: Ann's {name} list"
            assert web.results(bob.get(f"/api/{name}/")) == [], f"AC-2: Bob's {name} list is not empty"
        for path in (f"/api/projects/{self.ann_project}/", f"/api/assets/{self.ann_asset}/",
                     f"/api/jobs/{self.ann_job}/"):
            assert ann.get(path).status_code == 200, f"AC-2: Ann cannot read her own {path}"
            assert bob.get(path).status_code == 404, f"AC-2: {path} is not a 404 to Bob"
        control = ann.post(f"/api/jobs/{self.ann_job}/cancel/")  # a DONE job cannot be canceled: her own answer
        assert control.status_code == 409, f"AC-2: Ann's cancel of her DONE job: {control.status_code}"
        for method, path in (("POST", f"/api/jobs/{self.ann_job}/cancel/"), ("POST", f"/api/jobs/{self.ann_job}/requeue/"),
                             ("POST", f"/api/projects/{self.ann_project}/pause/"),
                             ("DELETE", f"/api/projects/{self.ann_project}/")):
            assert bob.request(method, path).status_code == 404, f"AC-2: Bob {method} {path} is not a 404"
        stolen = bob.post("/api/jobs/", {"name": "Bob on Ann's scene", "asset_id": self.ann_asset})
        assert stolen.status_code == 400 and "asset_id" in stolen.json(), f"AC-2: Ann's scene: {stolen.text}"
        into = bob.upload_scene(self.ann_project, "x.blend", TEST_SCENE)
        assert into.status_code == 400 and "project" in into.json(), f"AC-2: upload into Ann's project: {into.text}"
        copied = bob.get(self.ann_output)  # Ann's file address, copied
        assert copied.status_code == 404, f"AC-2: the copied file address answers {copied.status_code}"
        assert ann.get(self.ann_output).status_code == 200, "AC-2: the owner lost the file"
        for path in ("/api/users/", "/api/notifications/"):
            assert bob.get(path).status_code == 403, f"AC-2: Bob may read {path}"

        summary = bob.get("/api/farm-summary/")
        assert summary.status_code == 200, summary.text
        assert set(summary.json()) == {"machines_online", "machines_busy", "jobs_ahead", "queue_paused"}
        assert summary.json()["machines_online"] >= 1, "AC-2: the summary does not count the worker"
        workers = admin.get("/api/heartbeat/")
        assert workers.status_code == 200 and workers.json(), "AC-2: the admin sees no worker"
        for worker in workers.json():
            for field in ("hostname", "name"):
                assert not worker.get(field) or worker[field] not in summary.text, f"AC-2: summary shows {field}"
        return bob

    # AC-4 ----------------------------------------------------------------------------------------
    def _ac4_no_unreal_without_tick(self, admin, bob):
        def tick(on):
            answer = admin.request("PATCH", f"/api/users/{self.bob_id}/", json={"may_send_unreal": on})
            assert answer.status_code == 200, f"AC-4 tick: {answer.status_code} {answer.text}"

        def refused(answer, what):
            assert answer.status_code == 403 and answer.json()["code"] == "unreal_not_allowed", \
                f"AC-4: {what}: {answer.status_code} {answer.text}"

        tick(True)  # controls: with the tick the same calls work, so the refusals below are the tick's
        paired = bob.post("/api/client-pairing/", {"client_kind": "unreal"})
        assert paired.status_code == 201, f"AC-4 control, pairing: {paired.status_code} {paired.text}"
        mine = bob.post("/api/projects/", {"name": "Bob Unreal", "renderer": "UNREAL", "engine_build": UNREAL_BUILD})
        assert mine.status_code == 201, f"AC-4 control, Unreal project: {mine.status_code} {mine.text}"
        unreal_project = mine.json()["id"]
        tick(False)

        for what, method, path, body in UNREAL_CALLS:
            refused(bob.request(method.upper(), path, **({} if body is None else {"json": body})), what)
        form = {"name": "Share", "project": unreal_project, "source_type": "shared_project"}
        refused(bob.request("POST", "/api/assets/", files={key: (None, value) for key, value in form.items()}),
                "a shared-project asset")
        # A Blender scene into his own Unreal project is 400 under source_type (it needs a Blender project).
        scene = bob.upload_scene(unreal_project, "x.blend", TEST_SCENE)
        assert scene.status_code == 400, f"AC-4: a scene into an Unreal project: {scene.status_code} {scene.text}"
        assert "require a Blender project" in str(scene.json().get("source_type")), f"AC-4: the field: {scene.text}"

    # AC-3 ----------------------------------------------------------------------------------------
    def _ac3_admin_sees_both_and_delete_moves(self, admin, ann):
        names = {row["name"] for row in web.results(admin.get("/api/projects/"))}
        assert {"Ann's project", "Bob Unreal", "E2E Test Project"} <= names, f"AC-3: the admin's list: {names}"
        users = {row["username"] for row in web.results(admin.get("/api/users/"))}
        assert {"ann.a", "bob.b"} <= users, f"AC-3: the users list: {users}"
        seen = admin.get(f"/api/jobs/{self.ann_job}/")
        assert seen.status_code == 200 and seen.json()["assigned_worker_hostname"], "AC-3: the admin's view lacks the machine"

        deleted = admin.request("DELETE", f"/api/users/{self.ann_id}/")
        assert deleted.status_code == 200 and deleted.json() == {"moved_projects": 1}, f"AC-3: {deleted.text}"
        moved = admin.get(f"/api/projects/{self.ann_project}/").json()
        assert moved["owner_username"] == ADMIN_USERNAME, f"AC-3: the project's owner: {moved}"
        assert ann.get("/api/projects/").status_code in (401, 403), "AC-3: the deleted account still has a session"
