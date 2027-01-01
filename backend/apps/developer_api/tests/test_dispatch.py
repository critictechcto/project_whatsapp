"""The rules again at dispatch: a re-categorised template and a cancelled key."""

import pytest

from apps.developer_api import keys
from apps.developer_api.models import ApiRequest
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.message_templates.models import MessageTemplate

from .conftest import URL, error, payload, set_plan

pytestmark = pytest.mark.django_db

ACTIVITY = "/api/v1/developer/requests/"


def accept(api, **overrides) -> Message:
    response = api.post(URL, payload(**overrides), format="json")
    assert response.status_code == 202, response.content
    return ApiRequest.objects.get(pk=response.json()["id"]).message


def become_marketing(template) -> None:
    MessageTemplate.objects.filter(pk=template.pk).update(
        category=MessageTemplate.Category.MARKETING,
        previous_category=MessageTemplate.Category.UTILITY,
    )


def dispatch(message) -> Message:
    dispatch_message.apply(args=[str(message.pk)])
    message.refresh_from_db()
    return message


def test_utility_still_goes_out(api, template, fake_graph):
    message = dispatch(accept(api))
    assert message.status == Message.Status.SENT
    assert len(fake_graph.sent_messages) == 1


def test_recategorised_on_a_plan_without_campaigns_is_not_sent(
    api, workspace, template, fake_graph, auth_client
):
    set_plan(workspace, "seller")
    message = accept(api, marketing_permission=True)
    become_marketing(template)
    message = dispatch(message)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "template_now_marketing"
    assert message.error_message.startswith("Meta now treats this template as marketing")
    assert "plan" in message.error_message
    assert not fake_graph.sent_messages
    item = auth_client().get(ACTIVITY).json()["results"][0]
    assert item["status"] == "failed" and item["error_code"] == "template_now_marketing"


def test_recategorised_without_marketing_permission_is_not_sent(api, template, fake_graph):
    message = accept(api)
    become_marketing(template)
    message = dispatch(message)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "template_now_marketing"
    assert "marketing_permission" in message.error_message
    assert not fake_graph.sent_messages


def test_recategorised_with_marketing_permission_on_a_campaigns_plan_goes_out(
    api, workspace, template, fake_graph
):
    set_plan(workspace, "marketer")
    message = accept(api, marketing_permission=True)
    become_marketing(template)
    assert dispatch(message).status == Message.Status.SENT


def test_at_request_time_the_current_category_applies(api, workspace, template):
    become_marketing(template)
    set_plan(workspace, "seller")
    response = api.post(URL, payload(marketing_permission=True), format="json")
    assert error(response)["code"] == "feature_not_available"
    set_plan(workspace, "complete")
    response = api.post(URL, payload(), format="json")
    assert error(response)["code"] == "marketing_permission_required"


def test_messages_of_a_cancelled_key_are_stopped(api, new_key, user, template, fake_graph):
    message = accept(api)
    keys.cancel_key(new_key.api_key, by=user)
    message = dispatch(message)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "api_key_cancelled"
    assert not fake_graph.sent_messages


def test_other_sources_are_untouched(workspace, number, template, fake_graph):
    from apps.contacts.factories import ContactFactory
    from apps.inbox import sending

    contact = ContactFactory(workspace=workspace)
    message = sending.send_message(
        workspace=workspace,
        contact=contact,
        content=sending.TemplateContent(template, body_params=["A", "B"]),
        source=Message.Source.INBOX,
        dispatch=False,
    )
    become_marketing(template)
    contact.marketing_opt_in_status = "opted_in"
    contact.save()
    assert dispatch(message).status == Message.Status.SENT
