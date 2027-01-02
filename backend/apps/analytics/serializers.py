"""Response shapes for docs/contracts/analytics.md. ``FooSerializer`` produces component ``Foo``."""

from rest_framework import serializers

from apps.campaigns.models import Campaign
from apps.orders.models import Order
from common.roles import Role

from .schema_enums import (
    ALERT_AREAS,
    ALERT_KINDS,
    ALERT_LEVELS,
    ALERT_SUBJECT_TYPES,
    MESSAGE_SOURCES,
    PAYMENT_METHODS,
)


def rate_field():
    return serializers.DecimalField(
        max_digits=5, decimal_places=4, allow_null=True, help_text="0-1, or null"
    )


class AnalyticsRangeSerializer(serializers.Serializer):
    to = serializers.DateField()
    time_zone = serializers.CharField()
    previous_from = serializers.DateField()
    previous_to = serializers.DateField()

    def get_fields(self):
        fields = super().get_fields()
        return {"from": serializers.DateField(), **fields}


class AnalyticsTotalsSerializer(serializers.Serializer):
    messages_sent = serializers.IntegerField()
    messages_delivered = serializers.IntegerField()
    messages_read = serializers.IntegerField()
    messages_failed = serializers.IntegerField()
    messages_received = serializers.IntegerField()
    delivery_rate = rate_field()
    read_rate = rate_field()
    conversations_started = serializers.IntegerField()
    contacts_added = serializers.IntegerField()
    contacts_opted_in = serializers.IntegerField()
    contacts_opted_out = serializers.IntegerField()
    campaigns_sent = serializers.IntegerField()
    automation_runs = serializers.IntegerField()
    orders = serializers.IntegerField(allow_null=True)
    revenue_paise = serializers.IntegerField(allow_null=True)


class AnalyticsOverviewSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    current = AnalyticsTotalsSerializer()
    previous = AnalyticsTotalsSerializer()


class AnalyticsMessagePointSerializer(serializers.Serializer):
    date = serializers.DateField()
    sent = serializers.IntegerField()
    delivered = serializers.IntegerField()
    read = serializers.IntegerField()
    failed = serializers.IntegerField()
    received = serializers.IntegerField()


class AnalyticsSourceRowSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=MESSAGE_SOURCES)
    sent = serializers.IntegerField()
    delivered = serializers.IntegerField()
    read = serializers.IntegerField()
    failed = serializers.IntegerField()
    delivery_rate = rate_field()
    read_rate = rate_field()


class AnalyticsCategoryRowSerializer(serializers.Serializer):
    category = serializers.CharField(allow_blank=True)
    sent = serializers.IntegerField()
    delivered = serializers.IntegerField()
    read = serializers.IntegerField()
    failed = serializers.IntegerField()


class AnalyticsFailureRowSerializer(serializers.Serializer):
    error_code = serializers.CharField(allow_blank=True)
    count = serializers.IntegerField()


class AnalyticsMessagesSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    series = AnalyticsMessagePointSerializer(many=True)
    by_source = AnalyticsSourceRowSerializer(many=True)
    by_category = AnalyticsCategoryRowSerializer(many=True)
    failure_reasons = AnalyticsFailureRowSerializer(many=True)


class AnalyticsTemplateRowSerializer(serializers.Serializer):
    template_id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField(allow_blank=True)
    language = serializers.CharField(allow_blank=True)
    category = serializers.CharField(allow_blank=True)
    sent = serializers.IntegerField()
    delivered = serializers.IntegerField()
    read = serializers.IntegerField()
    failed = serializers.IntegerField()
    delivery_rate = rate_field()
    read_rate = rate_field()


class AnalyticsTemplatesSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    results = AnalyticsTemplateRowSerializer(many=True)


class AnalyticsCampaignRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=Campaign.Status.values)
    started_at = serializers.DateTimeField()
    total_count = serializers.IntegerField()
    sent_count = serializers.IntegerField()
    delivered_count = serializers.IntegerField()
    read_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    replied_count = serializers.IntegerField()
    delivery_rate = rate_field()
    read_rate = rate_field()
    reply_rate = rate_field()


class AnalyticsCampaignsSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    results = AnalyticsCampaignRowSerializer(many=True)


class AnalyticsTeamRowSerializer(serializers.Serializer):
    user_id = serializers.UUIDField()
    name = serializers.CharField()
    email = serializers.CharField()
    role = serializers.CharField()
    messages_sent = serializers.IntegerField()
    conversations_assigned = serializers.IntegerField()
    conversations_closed = serializers.IntegerField()


class AnalyticsTeamSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    results = AnalyticsTeamRowSerializer(many=True)


class AnalyticsCommercePointSerializer(serializers.Serializer):
    date = serializers.DateField()
    orders = serializers.IntegerField()
    revenue_paise = serializers.IntegerField()


class AnalyticsOrderStatusRowSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Order.Status.values)
    count = serializers.IntegerField()


class AnalyticsPaymentMethodRowSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=PAYMENT_METHODS, allow_blank=True)
    orders = serializers.IntegerField()
    revenue_paise = serializers.IntegerField()


class AnalyticsProductRowSerializer(serializers.Serializer):
    product_id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField()
    quantity = serializers.IntegerField()
    revenue_paise = serializers.IntegerField()


class AnalyticsCommerceSerializer(serializers.Serializer):
    range = AnalyticsRangeSerializer()
    series = AnalyticsCommercePointSerializer(many=True)
    orders = serializers.IntegerField()
    paid_orders = serializers.IntegerField()
    revenue_paise = serializers.IntegerField()
    average_order_paise = serializers.IntegerField(allow_null=True)
    by_status = AnalyticsOrderStatusRowSerializer(many=True)
    by_payment_method = AnalyticsPaymentMethodRowSerializer(many=True)
    top_products = AnalyticsProductRowSerializer(many=True)


class AnalyticsMetaSpendCategorySerializer(serializers.Serializer):
    category = serializers.CharField(help_text="Lower-case pricing category as Meta sent it.")
    messages = serializers.IntegerField()
    billable = serializers.IntegerField(help_text="Messages Meta marked `billable=true`.")
    unknown = serializers.IntegerField(help_text="Messages Meta hasn't reported `billable` for.")
    estimated_paise = serializers.IntegerField()


class AnalyticsMetaSpendNumberSerializer(serializers.Serializer):
    phone_number_id = serializers.UUIDField()
    display_phone_number = serializers.CharField()
    categories = AnalyticsMetaSpendCategorySerializer(many=True)
    service_free_used = serializers.IntegerField(
        help_text="Service messages counted against the monthly free allowance (display only)."
    )
    estimated_paise = serializers.IntegerField()


class AnalyticsPaymentIssueSerializer(serializers.Serializer):
    failed_last_7_days = serializers.IntegerField()
    last_failed_at = serializers.DateTimeField(allow_null=True)
    active = serializers.BooleanField(
        help_text=(
            "Meta's newest 131042 on one of the workspace's accounts has no outbound message "
            "accepted by Meta after it (the `meta_payment` alert)."
        )
    )


class AnalyticsMetaSpendSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="Calendar month `YYYY-MM` in the workspace time zone.")
    time_zone = serializers.CharField()
    rates_as_of = serializers.DateField()
    free_service_per_number = serializers.IntegerField()
    rates = serializers.DictField(
        child=serializers.CharField(),
        help_text="INR per message before GST, by lower-case category.",
    )
    numbers = AnalyticsMetaSpendNumberSerializer(many=True)
    total_estimated_paise = serializers.IntegerField()
    payment_issue = AnalyticsPaymentIssueSerializer()


# --- Workspace alerts --------------------------------------------------------------------------


class AlertSubjectSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=ALERT_SUBJECT_TYPES)
    id = serializers.CharField()
    name = serializers.CharField(help_text="Account or campaign name, or the display number.")


class AlertSerializer(serializers.Serializer):
    key = serializers.CharField(help_text="Stable while the alert lasts: kind and subject id.")
    kind = serializers.ChoiceField(choices=ALERT_KINDS)
    level = serializers.ChoiceField(
        choices=ALERT_LEVELS,
        help_text="`urgent`: sending or selling is stopped; `attention`; `info`.",
    )
    area = serializers.ChoiceField(
        choices=ALERT_AREAS, help_text="The dashboard area that holds the fix."
    )
    setup = serializers.BooleanField(help_text="A setup step to finish, not an error.")
    subject = AlertSubjectSerializer(allow_null=True)
    code = serializers.CharField(help_text="Meta's error code behind it, when there is one.")
    count = serializers.IntegerField(help_text="Messages or recipients affected, when counted.")
    since = serializers.DateTimeField(allow_null=True)
    action_role = serializers.ChoiceField(
        choices=Role.choices,
        help_text="The lowest role that can fix it; others are told to ask an owner or admin.",
    )
    seen_key = serializers.CharField(
        help_text="Set on alerts that last until their page is opened: post it to `alerts/seen/`."
    )
    campaigns = AlertSubjectSerializer(
        many=True,
        help_text=(
            "Campaigns this account or number problem paused: they are listed here instead of as "
            "separate `campaign_paused` alerts."
        ),
    )


class AlertsSerializer(serializers.Serializer):
    alerts = AlertSerializer(many=True)
    whatsapp_account_count = serializers.IntegerField(
        help_text="Connected WhatsApp Business Accounts: name the account when more than one."
    )


class AlertSeenSerializer(serializers.Serializer):
    key = serializers.CharField(max_length=128)
