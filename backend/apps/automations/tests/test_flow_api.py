"""Flow API: CRUD and the shape check, validate, publish (checks, plan gate, versions), pause,
activate, versions, restore, test (engine mocked), sessions, roles and tenant isolation."""

import uuid

import pytest

from apps.automations.factories import (
    FlowFactory,
    FlowSessionFactory,
    FlowVersionFactory,
    simple_graph,
)
from apps.automations.flows import engine as flow_engine
from apps.automations.flows import spec
from apps.automations.models import Flow, FlowSession, FlowStepLog, FlowVersion
from apps.billing.tests.test_entitlements import set_status
from apps.contacts.factories import ContactFactory
from apps.inbox.factories import ConversationFactory
from apps.whatsapp.factories import PhoneNumberFactory
from common.roles import Role
from common.testing import assert_tenant_isolated, result_ids

pytestmark = pytest.mark.django_db

BASE = "/api/v1/automations"
FLOWS = f"{BASE}/flows/"
SESSIONS = f"{BASE}/flow-sessions/"


def ready_graph(text: str = "Hi! How can we help?") -> dict:
    """``simple_graph`` plus an end node: ``send_message`` needs its ``next`` connected."""
    graph = simple_graph(text)
    graph["nodes"].append(
        {"id": "done", "type": "end", "position": {"x": 0, "y": 320}, "config": {}}
    )
    graph["edges"].append(
        {"id": "e_done", "source": "welcome", "source_handle": "next", "target": "done"}
    )
    return graph


def flow_url(flow, suffix: str = "") -> str:
    return f"{FLOWS}{flow.pk}/{suffix + '/' if suffix else ''}"


def session_url(session, suffix: str = "") -> str:
    return f"{SESSIONS}{session.pk}/{suffix + '/' if suffix else ''}"


def published(workspace, **kwargs) -> Flow:
    """An active flow with version 1 of its draft."""
    flow = FlowFactory(workspace=workspace, **kwargs)
    version = FlowVersionFactory(flow=flow, number=1)
    flow.published_version = version
    flow.status = Flow.Status.ACTIVE
    flow.trigger = "keyword"
    flow.keywords = ["hi"]
    flow.save()
    return flow


@pytest.fixture
def admin(auth_client):
    return auth_client(Role.ADMIN)


@pytest.fixture
def no_flows_plan(workspace):
    set_status(workspace, "active", plan="marketer")


# --- CRUD ---------------------------------------------------------------------------------------


def test_create_with_the_default_graph(admin, workspace):
    response = admin.post(FLOWS, {"name": "Welcome"}, format="json")

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["status"] == "draft"
    assert body["draft_graph"] == spec.default_graph()
    assert body["published_version"] is None
    assert body["has_unpublished_changes"] is True
    assert body["trigger"] is None
    assert body["live_sessions"] == 0
    assert body["session_timeout_minutes"] == 1440
    assert Flow.objects.get(pk=body["id"]).workspace == workspace


def test_create_with_a_graph_and_number(admin, workspace):
    number = PhoneNumberFactory(workspace=workspace, waba__workspace=workspace)
    body = {
        "name": "Menu",
        "phone_number_id": str(number.pk),
        "priority": 3,
        "session_timeout_minutes": 60,
        "draft_graph": simple_graph(),
    }

    response = admin.post(FLOWS, body, format="json")

    assert response.status_code == 201, response.content
    data = response.json()
    assert data["draft_graph"] == simple_graph()
    assert (data["phone_number_id"], data["priority"]) == (str(number.pk), 3)


def test_create_rejects_a_foreign_number(admin, other_workspace):
    number = PhoneNumberFactory(workspace=other_workspace, waba__workspace=other_workspace)
    response = admin.post(FLOWS, {"name": "x", "phone_number_id": str(number.pk)}, format="json")
    assert response.status_code == 400
    assert "phone_number_id" in response.json()["error"]["details"]


def test_list_retrieve_and_filter(auth_client, workspace):
    draft = FlowFactory(workspace=workspace)
    active = published(workspace)
    FlowSessionFactory(version=active.published_version)
    viewer = auth_client(Role.VIEWER)

    assert result_ids(viewer.get(FLOWS)) == {str(draft.pk), str(active.pk)}
    assert result_ids(viewer.get(FLOWS, {"status": "active"})) == {str(active.pk)}
    assert viewer.get(FLOWS, {"status": "nope"}).status_code == 400

    body = viewer.get(flow_url(active)).json()
    assert body["live_sessions"] == 1
    assert body["published_version"]["number"] == 1
    assert body["has_unpublished_changes"] is False
    assert body["keywords"] == ["hi"]


def test_patch_saves_a_draft(admin, workspace):
    flow = FlowFactory(workspace=workspace)
    graph = simple_graph("Changed")
    graph["nodes"].append(  # open ends are fine in a draft
        {"id": "loose", "type": "send_buttons", "position": {"x": 1.5, "y": 2}, "config": {}}
    )

    response = admin.patch(flow_url(flow), {"draft_graph": graph, "name": "New"}, format="json")

    assert response.status_code == 200, response.content
    flow.refresh_from_db()
    assert flow.name == "New"
    assert flow.draft_graph["nodes"][1]["config"] == {"text": "Changed"}
    assert flow.draft_graph["nodes"][2]["position"] == {"x": 1.5, "y": 2.0}


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda g: g["nodes"].append(dict(g["nodes"][1])), ("nodes", "2", "id")),
        (lambda g: g["edges"].append(dict(g["edges"][0])), ("edges", "1", "id")),
        (
            lambda g: g["edges"].append(
                {"id": "e9", "source": "start", "source_handle": "next", "target": "ghost"}
            ),
            ("edges", "1", "target"),
        ),
        (
            lambda g: g["nodes"].append(
                {"id": "s2", "type": "start", "position": {"x": 0, "y": 0}, "config": {}}
            ),
            ("nodes", "2", "type"),
        ),
        (
            lambda g: g["nodes"].append(
                {"id": "x", "type": "teleport", "position": {"x": 0, "y": 0}, "config": {}}
            ),
            ("nodes", "2", "type"),
        ),
        (lambda g: g["nodes"][1].update(id="bad id"), ("nodes", "1", "id")),
        (lambda g: g["nodes"][1].pop("position"), ("nodes", "1", "position")),
    ],
)
def test_patch_shape_errors(admin, workspace, mutate, path):
    flow = FlowFactory(workspace=workspace)
    graph = simple_graph()
    mutate(graph)

    response = admin.patch(flow_url(flow), {"draft_graph": graph}, format="json")

    assert response.status_code == 400, response.content
    details = response.json()["error"]["details"]["draft_graph"]
    for key in path:
        details = details[key] if isinstance(details, dict) else details[int(key)]
    assert details
    flow.refresh_from_db()
    assert flow.draft_graph == simple_graph()


def test_patch_size_limits(admin, workspace):
    flow = FlowFactory(workspace=workspace)
    nodes = [
        {"id": f"n{i}", "type": "end", "position": {"x": 0, "y": 0}, "config": {}}
        for i in range(201)
    ]
    response = admin.patch(
        flow_url(flow), {"draft_graph": {"nodes": nodes, "edges": []}}, format="json"
    )
    assert response.status_code == 400
    assert "nodes" in response.json()["error"]["details"]["draft_graph"]


def test_delete_removes_the_flow_and_its_sessions(admin, workspace):
    flow = published(workspace)
    FlowSessionFactory(version=flow.published_version)

    response = admin.delete(flow_url(flow))

    assert response.status_code == 204
    assert not Flow.objects.filter(pk=flow.pk).exists()
    assert not FlowSession.objects.filter(flow_id=flow.pk).exists()
    assert not FlowVersion.objects.filter(flow_id=flow.pk).exists()


# --- Validate and publish -----------------------------------------------------------------------


def test_validate(admin, workspace):
    flow = FlowFactory(workspace=workspace, draft_graph=ready_graph())
    assert admin.post(flow_url(flow, "validate")).json() == {"valid": True, "issues": []}

    flow.draft_graph = spec.default_graph()
    flow.save()
    body = admin.post(flow_url(flow, "validate")).json()
    assert body["valid"] is False
    assert body["issues"] == [
        {
            "severity": "error",
            "code": "handle_not_connected",
            "message": "Connect the 'next' output.",
            "node_id": "start",
            "field": "next",
        }
    ]


def test_validate_reports_warnings_as_valid(admin, workspace):
    graph = ready_graph("Hi {{name}}")
    flow = FlowFactory(workspace=workspace, draft_graph=graph)
    body = admin.post(flow_url(flow, "validate")).json()
    assert body["valid"] is True
    assert [i["code"] for i in body["issues"]] == ["variable_not_saved"]


def test_publish(admin, workspace, user):
    graph = ready_graph()
    graph["nodes"][0]["config"] = {
        "trigger": "keyword",
        "keywords": [" Hello ", "HI", "hi"],
        "keyword_match": "contains",
    }
    flow = FlowFactory(workspace=workspace, draft_graph=graph)

    response = admin.post(flow_url(flow, "publish"))

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "active"
    assert body["published_version"]["number"] == 1
    assert body["has_unpublished_changes"] is False
    assert (body["trigger"], body["keywords"], body["keyword_match"]) == (
        "keyword",
        ["hello", "hi"],
        "contains",
    )
    version = FlowVersion.objects.get(flow=flow)
    assert version.graph == graph
    assert version.workspace == workspace
    assert version.published_by is not None


def test_publish_numbers_versions_and_keeps_old_ones(admin, workspace):
    flow = FlowFactory(workspace=workspace, draft_graph=ready_graph())
    admin.post(flow_url(flow, "publish"))
    flow.refresh_from_db()
    flow.draft_graph = ready_graph("Second")
    flow.save()
    assert admin.get(flow_url(flow)).json()["has_unpublished_changes"] is True

    body = admin.post(flow_url(flow, "publish")).json()

    assert body["published_version"]["number"] == 2
    versions = FlowVersion.objects.filter(flow=flow).order_by("number")
    assert [v.number for v in versions] == [1, 2]
    assert versions[0].graph == ready_graph()
    assert versions[1].graph == ready_graph("Second")


def test_publish_manual_trigger_has_no_keywords(admin, workspace):
    graph = ready_graph()
    graph["nodes"][0]["config"] = {"trigger": "manual", "keywords": ["ignored"]}
    flow = FlowFactory(workspace=workspace, draft_graph=graph)
    body = admin.post(flow_url(flow, "publish")).json()
    assert (body["trigger"], body["keywords"]) == ("manual", [])


def test_publish_invalid(admin, workspace):
    flow = FlowFactory(workspace=workspace, draft_graph=spec.default_graph())

    response = admin.post(flow_url(flow, "publish"))

    assert response.status_code == 400, response.content
    error = response.json()["error"]
    assert error["code"] == "flow_invalid"
    assert error["message"]
    assert error["details"]["issues"] == [
        {
            "severity": "error",
            "code": "handle_not_connected",
            "message": "Connect the 'next' output.",
            "node_id": "start",
            "field": "next",
        }
    ]
    flow.refresh_from_db()
    assert flow.status == "draft" and flow.published_version is None
    assert not FlowVersion.objects.filter(flow=flow).exists()


def test_publish_needs_the_plan_feature(admin, workspace, no_flows_plan):
    flow = FlowFactory(workspace=workspace, draft_graph=spec.default_graph())

    response = admin.post(flow_url(flow, "publish"))

    # The plan gate comes before the checks.
    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == "feature_not_available"
    assert not FlowVersion.objects.filter(flow=flow).exists()


# --- Pause and activate -------------------------------------------------------------------------


def test_pause_ends_live_sessions(admin, workspace):
    flow = published(workspace)
    live = FlowSessionFactory(version=flow.published_version, wait_until="2030-01-01T00:00:00Z")
    done = FlowSessionFactory(version=flow.published_version, status=FlowSession.Status.COMPLETED)
    other = FlowSessionFactory(version=published(workspace).published_version)

    response = admin.post(flow_url(flow, "pause"))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "paused"
    assert response.json()["live_sessions"] == 0
    live.refresh_from_db()
    assert live.status == "expired" and live.ended_at is not None and live.wait_until is None
    done.refresh_from_db()
    assert done.status == "completed" and done.ended_at is None
    other.refresh_from_db()
    assert other.is_live


def test_pause_a_draft_keeps_it_a_draft(admin, workspace):
    flow = FlowFactory(workspace=workspace)
    assert admin.post(flow_url(flow, "pause")).json()["status"] == "draft"


def test_activate(admin, workspace):
    flow = published(workspace)
    admin.post(flow_url(flow, "pause"))

    response = admin.post(flow_url(flow, "activate"))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "active"


def test_activate_needs_a_published_version(admin, workspace):
    response = admin.post(flow_url(FlowFactory(workspace=workspace), "activate"))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_not_published"


def test_activate_needs_the_plan_feature(admin, workspace, no_flows_plan):
    flow = published(workspace, status=Flow.Status.PAUSED)
    Flow.objects.filter(pk=flow.pk).update(status=Flow.Status.PAUSED)

    response = admin.post(flow_url(flow, "activate"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "feature_not_available"
    flow.refresh_from_db()
    assert flow.status == "paused"


# --- Versions and restore -----------------------------------------------------------------------


def test_versions_newest_first(auth_client, workspace, user):
    flow = FlowFactory(workspace=workspace)
    v1 = FlowVersionFactory(flow=flow, number=1, published_by=user)
    v2 = FlowVersionFactory(flow=flow, number=2)
    FlowVersionFactory(flow=FlowFactory(workspace=workspace), number=1)

    response = auth_client(Role.VIEWER).get(flow_url(flow, "versions"))

    assert response.status_code == 200
    results = response.json()["results"]
    assert [r["id"] for r in results] == [str(v2.pk), str(v1.pk)]
    assert results[1]["published_by"]["id"] == str(user.pk)
    assert results[0]["published_by"] is None


def test_restore(admin, workspace):
    flow = FlowFactory(workspace=workspace, draft_graph=simple_graph("Old"))
    version = FlowVersionFactory(flow=flow, number=1)
    flow.draft_graph = simple_graph("New")
    flow.save()

    response = admin.post(flow_url(flow, "restore"), {"version_id": str(version.pk)}, format="json")

    assert response.status_code == 200, response.content
    assert response.json()["draft_graph"] == simple_graph("Old")
    flow.refresh_from_db()
    assert flow.draft_graph == simple_graph("Old")


def test_restore_needs_a_version_of_this_flow(admin, workspace):
    flow = FlowFactory(workspace=workspace)
    foreign = FlowVersionFactory(flow=FlowFactory(workspace=workspace), number=1)
    for version_id in (str(foreign.pk), str(uuid.uuid4())):
        response = admin.post(flow_url(flow, "restore"), {"version_id": version_id}, format="json")
        assert response.status_code == 400
        assert "version_id" in response.json()["error"]["details"]


# --- Test run -----------------------------------------------------------------------------------


@pytest.fixture
def fake_engine(monkeypatch):
    calls = []

    def start_session(*, flow, conversation, source, trigger_message=None):
        calls.append({"flow": flow, "conversation": conversation, "source": source})
        return FlowSession.objects.create(
            workspace=flow.workspace,
            flow=flow,
            version=flow.published_version,
            conversation=conversation,
            contact=conversation.contact,
            source=source,
        )

    monkeypatch.setattr(flow_engine, "start_session", start_session)
    return calls


def test_test_starts_a_session(admin, workspace, contact, conversation, fake_engine):
    older = ConversationFactory(workspace=workspace, contact=contact)
    older.last_message_at = None
    older.save()
    flow = published(workspace)

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(contact.pk)}, format="json")

    assert response.status_code == 202, response.content
    session = FlowSession.objects.get(pk=response.json()["session_id"])
    assert session.source == "test"
    assert fake_engine == [{"flow": flow, "conversation": conversation, "source": "test"}]


def test_test_uses_the_flows_number(admin, workspace, contact, conversation, fake_engine):
    other_number = PhoneNumberFactory(workspace=workspace, waba__workspace=workspace)
    flow = published(workspace, phone_number=other_number)

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(contact.pk)}, format="json")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_conversation"


def test_test_errors(admin, workspace, other_workspace, contact, conversation, fake_engine):
    flow = published(workspace)
    lonely = ContactFactory(workspace=workspace)
    foreign = ContactFactory(workspace=other_workspace)

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(foreign.pk)}, format="json")
    assert response.status_code == 400
    assert "contact_id" in response.json()["error"]["details"]

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(lonely.pk)}, format="json")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "no_conversation")

    draft = FlowFactory(workspace=workspace)
    response = admin.post(flow_url(draft, "test"), {"contact_id": str(contact.pk)}, format="json")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "flow_not_active")
    assert fake_engine == []


def test_test_maps_the_engine_error(admin, workspace, contact, conversation, monkeypatch):
    def refuse(**kwargs):
        raise flow_engine.FlowNotActive("paused meanwhile")

    monkeypatch.setattr(flow_engine, "start_session", refuse)
    flow = published(workspace)

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(contact.pk)}, format="json")

    assert (response.status_code, response.json()["error"]["code"]) == (409, "flow_not_active")


def test_test_needs_the_plan_feature(admin, workspace, contact, conversation, fake_engine):
    flow = published(workspace)
    set_status(workspace, "active", plan="marketer")

    response = admin.post(flow_url(flow, "test"), {"contact_id": str(contact.pk)}, format="json")

    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "feature_not_available",
    )


# --- Sessions -----------------------------------------------------------------------------------


def test_session_list_filters(auth_client, workspace):
    flow = published(workspace)
    waiting = FlowSessionFactory(version=flow.published_version)
    done = FlowSessionFactory(version=flow.published_version, status=FlowSession.Status.COMPLETED)
    elsewhere = FlowSessionFactory(version=published(workspace).published_version)
    viewer = auth_client(Role.VIEWER)

    assert result_ids(viewer.get(SESSIONS)) == {str(waiting.pk), str(done.pk), str(elsewhere.pk)}
    assert result_ids(viewer.get(SESSIONS, {"flow": str(flow.pk)})) == {
        str(waiting.pk),
        str(done.pk),
    }
    assert result_ids(viewer.get(SESSIONS, {"status": "completed"})) == {str(done.pk)}
    assert result_ids(viewer.get(SESSIONS, {"contact": str(waiting.contact_id)})) == {
        str(waiting.pk)
    }
    assert viewer.get(SESSIONS, {"flow": "nope"}).status_code == 400
    assert viewer.get(SESSIONS, {"status": "nope"}).status_code == 400

    item = viewer.get(SESSIONS, {"contact": str(waiting.contact_id)}).json()["results"][0]
    assert item["flow"] == {"id": str(flow.pk), "name": flow.name}
    assert item["version_number"] == 1
    assert item["current_node_id"] == "welcome"
    assert "steps" not in item


def make_step(session, node_id: str, status: str = "succeeded") -> FlowStepLog:
    return FlowStepLog.objects.create(
        workspace=session.workspace,
        session=session,
        node_id=node_id,
        node_type="send_message",
        status=status,
        trigger_key=f"wamid.{node_id}",
    )


def test_session_detail_has_steps_oldest_first(auth_client, workspace):
    session = FlowSessionFactory(version=published(workspace).published_version)
    first = make_step(session, "start")
    second = make_step(session, "welcome", "waiting")

    body = auth_client(Role.VIEWER).get(session_url(session)).json()

    assert [s["id"] for s in body["steps"]] == [str(first.pk), str(second.pk)]
    assert body["steps"][1]["status"] == "waiting"


def test_end_a_session(admin, workspace):
    session = FlowSessionFactory(version=published(workspace).published_version)
    make_step(session, "start")

    response = admin.post(session_url(session, "end"))

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "completed"
    assert body["ended_at"] is not None
    assert len(body["steps"]) == 1

    # Ending an ended session changes nothing.
    ended_at = body["ended_at"]
    again = admin.post(session_url(session, "end")).json()
    assert (again["status"], again["ended_at"]) == ("completed", ended_at)


def test_end_keeps_other_ended_statuses(admin, workspace):
    session = FlowSessionFactory(
        version=published(workspace).published_version, status=FlowSession.Status.HANDED_OVER
    )
    assert admin.post(session_url(session, "end")).json()["status"] == "handed_over"


# --- Roles and isolation ------------------------------------------------------------------------


def test_viewers_read(auth_client, workspace):
    flow = published(workspace)
    session = FlowSessionFactory(version=flow.published_version)
    viewer = auth_client(Role.VIEWER)
    for url in (FLOWS, flow_url(flow), flow_url(flow, "versions"), SESSIONS, session_url(session)):
        assert viewer.get(url).status_code == 200, url


@pytest.mark.parametrize("role", [Role.VIEWER, Role.AGENT])
def test_writes_need_admin(auth_client, workspace, contact, conversation, fake_engine, role):
    flow = published(workspace)
    session = FlowSessionFactory(version=flow.published_version)
    client = auth_client(role)
    writes = [
        ("post", FLOWS, {"name": "x"}),
        ("patch", flow_url(flow), {"name": "y"}),
        ("post", flow_url(flow, "validate"), None),
        ("post", flow_url(flow, "publish"), None),
        ("post", flow_url(flow, "pause"), None),
        ("post", flow_url(flow, "activate"), None),
        ("post", flow_url(flow, "restore"), {"version_id": str(flow.published_version_id)}),
        ("post", flow_url(flow, "test"), {"contact_id": str(contact.pk)}),
        ("post", session_url(session, "end"), None),
        ("delete", flow_url(flow), None),
    ]
    for method, url, body in writes:
        response = getattr(client, method)(url, body, format="json")
        assert response.status_code == 403, (method, url, response.content)
        assert response.json()["error"]["code"] == "insufficient_role"


def test_admin_can_write(auth_client, workspace):
    flow = FlowFactory(workspace=workspace, draft_graph=ready_graph())
    client = auth_client(Role.ADMIN)
    assert client.patch(flow_url(flow), {"name": "y"}, format="json").status_code == 200
    assert client.post(flow_url(flow, "publish")).status_code == 200


def test_tenant_isolation(auth_client, other_workspace, contact, conversation, fake_engine):
    flow = published(other_workspace)
    session = FlowSessionFactory(version=flow.published_version)
    outsider = auth_client(workspace=other_workspace)
    mine = auth_client()

    assert_tenant_isolated(mine, object_id=flow.pk, list_url=FLOWS, detail_url=flow_url(flow))
    assert_tenant_isolated(
        mine, object_id=session.pk, list_url=SESSIONS, detail_url=session_url(session)
    )
    for suffix in ("validate", "publish", "pause", "activate"):
        assert mine.post(flow_url(flow, suffix)).status_code == 404, suffix
    assert mine.get(flow_url(flow, "versions")).status_code == 404
    assert mine.post(session_url(session, "end")).status_code == 404
    assert mine.delete(flow_url(flow)).status_code == 404
    # The outsider (owner of the other workspace) still sees it.
    assert outsider.get(flow_url(flow)).status_code == 200
    session.refresh_from_db()
    assert session.is_live
