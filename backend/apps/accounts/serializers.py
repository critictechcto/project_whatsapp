from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from common.email_verification import must_verify_email
from common.roles import Role

from .tokens import check_password_reset_token

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    email_verification_required = serializers.SerializerMethodField(
        help_text=(
            "True while this user must confirm their email before connecting a WhatsApp number, "
            "sending a campaign or inviting people (403 `email_not_verified`)."
        )
    )

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "full_name",
            "date_joined",
            "email_verified_at",
            "email_verification_required",
        )
        read_only_fields = ("id", "email", "date_joined", "email_verified_at")

    def get_email_verification_required(self, user) -> bool:
        return must_verify_email(user)


class WorkspaceMembershipSummarySerializer(serializers.Serializer):
    workspace_id = serializers.UUIDField(source="workspace.id")
    workspace_name = serializers.CharField(source="workspace.name")
    workspace_slug = serializers.CharField(source="workspace.slug")
    role = serializers.ChoiceField(choices=Role.choices)


class MeSerializer(UserSerializer):
    memberships = serializers.SerializerMethodField()

    class Meta(UserSerializer.Meta):
        fields = (*UserSerializer.Meta.fields, "memberships")

    @extend_schema_field(WorkspaceMembershipSummarySerializer(many=True))
    def get_memberships(self, user):
        memberships = (
            user.memberships.filter(workspace__is_active=True)
            .select_related("workspace")
            .order_by("workspace__name")
        )
        return WorkspaceMembershipSummarySerializer(memberships, many=True).data


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)

    def validate_email(self, value: str) -> str:
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        candidate = User(email=attrs["email"], full_name=attrs.get("full_name", ""))
        try:
            validate_password(attrs["password"], user=candidate)
        except Exception as exc:
            messages = getattr(exc, "messages", [str(exc)])
            raise serializers.ValidationError({"password": messages}) from exc
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(
            email=validated_data["email"],
            password=validated_data["password"],
            full_name=validated_data.get("full_name", ""),
        )


class AccessTokenSerializer(serializers.Serializer):
    """Auth responses carry the access token only; the refresh token is an HttpOnly cookie."""

    access = serializers.CharField()


class RegisterResponseSerializer(serializers.Serializer):
    user = UserSerializer()
    access = serializers.CharField()


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, style={"input_type": "password"})
    new_password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate_current_password(self, value: str) -> str:
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value: str) -> str:
        validate_password(value, user=self.context["request"].user)
        return value


INVALID_LINK = "This link is invalid or has expired."


class EmailVerifySerializer(serializers.Serializer):
    token = serializers.CharField(max_length=1024)


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=512)
    new_password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate(self, attrs):
        user = check_password_reset_token(attrs["token"])
        if user is None:
            raise serializers.ValidationError({"token": [INVALID_LINK]})
        try:
            validate_password(attrs["new_password"], user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)}) from exc
        attrs["user"] = user
        return attrs
