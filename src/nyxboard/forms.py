from copy import deepcopy
from time import time

import ipaddress
from typing import Any
import httpx
from django import forms
from django.core.validators import URLValidator
from django.db import router, transaction
from django.db.models import Case, F, When, PositiveIntegerField, TextField
from django.db.models.functions import Cast
from django.utils.crypto import constant_time_compare, salted_hmac
import json

from .models import Service, HealthCheck
from nyxmon.domain import CheckType
from nyxmon.domain.dns_config import MAX_DNS_SERVERS, expected_ip_error
from nyxmon.domain.json_metrics_config import ALLOWED_OPERATORS, ALLOWED_SEVERITIES
from nyxmon.domain.ping_config import PingCheckConfig, normalize_ping_target


STORED_PASSWORD_TARGET_ERROR = (
    "Re-enter the password. The stored password is only reused while the "
    "server it is sent to stays the same and TLS is not weakened."
)


def _stored_mail_password_reusable(
    stored: dict[str, Any],
    submitted: dict[str, Any],
    *,
    tls_key: str,
    default_port: int,
    default_tls: str,
) -> bool:
    """Whether a stored mail password would still go to the same server.

    The host, port and TLS mode must be unchanged, and certificate
    verification must not be switched off in the same edit.
    """

    def target(config: dict[str, Any], tls_value: object) -> tuple[str, str, str]:
        return (
            str(config.get("host") or "").strip().lower(),
            str(config.get("port") or default_port),
            str(tls_value or default_tls),
        )

    if target(stored, stored.get(tls_key)) != target(
        submitted, submitted.get("tls_mode")
    ):
        return False
    return stored.get("verify") is False or submitted.get("verify") is not False


def _url_password_target(url: object) -> tuple[str, str, int] | None:
    """The origin (scheme, host, port) a stored Basic Auth password is sent to.

    Parsed with httpx, the client that sends the request, so the comparison
    sees the same host and port. ``None`` means the origin is unknown; callers
    must not reuse a stored password then.
    """
    try:
        parsed = httpx.URL(str(url or "").strip())
        scheme = parsed.scheme.lower()
        # Decoding the host can fail late (invalid IDNA labels raise here).
        host = parsed.host.lower()
        port = parsed.port or {"http": 80, "https": 443}.get(scheme)
    except Exception:  # noqa: BLE001 - any parse failure means "unknown origin"
        return None
    if not host or port is None:
        return None
    return (scheme, host, port)


def ascii_domain(domain: str) -> str:
    """Return ``domain`` with its non-ASCII labels in ``xn--`` form.

    The agent accepts only that form in DNS names and mail addresses. ASCII
    labels stay untouched: ``_dmarc`` is a valid DNS label but not valid IDNA.

    Raises:
        forms.ValidationError: If a label has no ``xn--`` form.
    """
    try:
        return ".".join(
            label
            if label.isascii()
            else httpx.URL(scheme="http", host=label).raw_host.decode("ascii")
            for label in domain.split(".")
        )
    except (httpx.InvalidURL, UnicodeError):
        raise forms.ValidationError(f"Invalid domain name: {domain}") from None


def ascii_mail_address(address: str) -> str:
    """Return ``address`` with its domain in the form the agent accepts."""
    local, at, domain = address.rpartition("@")
    return f"{local}{at}{ascii_domain(domain)}"


SERVICE_EDIT_CONFLICT = (
    "This service changed or was deleted. Please reload and reconcile your edits."
)


class ServiceForm(forms.ModelForm):
    """Form for creating and updating Service objects."""

    definition_revision = forms.CharField(required=False, widget=forms.HiddenInput())

    def __init__(self, *args, require_revision=False, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_name = self.instance.name
        self._revision = salted_hmac(
            "nyxboard.service-definition",
            json.dumps([self.instance.pk, self._original_name]),
            algorithm="sha256",
        ).hexdigest()
        self.fields["definition_revision"].initial = self._revision
        self.fields["definition_revision"].required = bool(
            require_revision and self.instance.pk
        )

    def clean_definition_revision(self):
        revision = self.cleaned_data.get("definition_revision")
        if revision and not constant_time_compare(revision, self._revision):
            raise forms.ValidationError(SERVICE_EDIT_CONFLICT, code="conflict")
        return revision

    def save(self, commit=True):
        instance = super().save(commit=False)
        if commit:
            if instance._state.adding:
                instance.save()
            else:
                using = router.db_for_write(Service, instance=instance)
                changed = (
                    Service.objects.using(using)
                    .filter(pk=instance.pk, name=self._original_name)
                    .update(name=instance.name)
                )
                if changed != 1:
                    raise DefinitionConflict
        return instance

    class Meta:
        model = Service
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-control"})}


DEFINITION_FIELDS = (
    "name",
    "service_id",
    "check_type",
    "url",
    "check_interval",
    "disabled",
    "data",
)
EDIT_CONFLICT = (
    "This check changed or was deleted. Please reload and reconcile your edits."
)


# Keys of ``HealthCheck.data`` the agent reads for every check type. No form
# shows them, so the forms that rebuild ``data`` have to carry them over.
SHARED_DATA_KEYS = (
    "notification_policy",
    "notification_suppression",
    "site_dependency",
    "max_runtime_seconds",
)


class DefinitionConflict(Exception):
    """An edit lost its definition compare-and-swap."""


def check_definition_revision(instance):
    """Opaque revision shared by edit forms and quick card mutations."""
    definition = {name: getattr(instance, name) for name in DEFINITION_FIELDS}
    return salted_hmac(
        "nyxboard.check-definition",
        json.dumps([instance.pk, definition], sort_keys=True),
        algorithm="sha256",
    ).hexdigest()


def current_definition_rows(instance, definition, *, using=None):
    """Fence the eventual UPDATE against every loaded definition field.

    Compare decoded JSON semantics, then include the exact stored text in the
    conditional update, accepting compact JSON from the Rust writer.
    """
    using = using or router.db_for_write(HealthCheck, instance=instance)
    candidates = (
        HealthCheck.objects.using(using)
        .filter(
            pk=instance.pk,
            **{key: value for key, value in definition.items() if key != "data"},
        )
        .annotate(definition_data_text=Cast("data", TextField()))
    )
    stored_data = candidates.values_list("definition_data_text", flat=True).first()
    if stored_data is None:
        raise DefinitionConflict(EDIT_CONFLICT)
    try:
        decoded_data = json.loads(stored_data)
    except (ValueError, RecursionError):
        raise DefinitionConflict(EDIT_CONFLICT) from None
    if json.dumps(decoded_data, sort_keys=True) != json.dumps(
        definition["data"], sort_keys=True
    ):
        raise DefinitionConflict(EDIT_CONFLICT)
    return candidates.filter(definition_data_text=stored_data)


class HealthCheckForm(forms.ModelForm):
    """Base form for all health checks.

    Contains only fields shared across all check types:
    - name, service, check_type, url, check_interval, disabled

    Note: 'url' field semantics vary by check type (URL for HTTP, domain for DNS).
    Subclasses may customize label and help text.
    """

    definition_revision = forms.CharField(required=False, widget=forms.HiddenInput())

    def __init__(self, *args, require_revision=False, **kwargs):
        super().__init__(*args, **kwargs)
        self._definition = {
            name: deepcopy(getattr(self.instance, name)) for name in DEFINITION_FIELDS
        }
        self._schedule = self.instance.next_check_time
        self._claim = self.instance.processing_started_at
        revision = check_definition_revision(self.instance)
        self._revision = revision
        self.fields["definition_revision"].initial = revision
        self.fields["definition_revision"].required = bool(
            require_revision and self.instance.pk
        )
        self._offer_stored_interval()
        if not self.instance.pk:
            # "Leave blank to keep existing" is wrong while nothing is stored.
            for name in ("password", "auth_password"):
                if name in self.fields:
                    self.fields[name].widget.attrs.pop("placeholder", None)

    def _offer_stored_interval(self):
        """Offer an interval set outside the dashboard (``add-check``, deploys).

        Without its own option a browser would submit the first one, and
        saving any other change would set the check to 30 seconds.
        """
        stored = self._definition["check_interval"]
        field = self.fields["check_interval"]
        choices = list(field.choices)
        self._unlisted_interval = None
        if self.instance.pk and stored not in dict(choices):
            self._unlisted_interval = stored
            label = f"{stored} seconds"
            if stored % 60 == 0:
                label = f"{stored // 60} minutes"
            field.choices = sorted([*choices, (stored, label)])

    def _get_validation_exclusions(self):
        # The form field has checked the choice; the model's list lacks it.
        exclude = super()._get_validation_exclusions()
        if (
            self._unlisted_interval is not None
            and self.cleaned_data.get("check_interval") == self._unlisted_interval
        ):
            exclude.add("check_interval")
        return exclude

    def _with_shared_data(self, data):
        """Return rebuilt ``data`` plus the stored keys no form shows."""
        stored = self._definition["data"]
        if not isinstance(stored, dict):
            return data
        shared = {key: stored[key] for key in SHARED_DATA_KEYS if key in stored}
        return {**data, **shared}

    def clean_definition_revision(self):
        revision = self.cleaned_data.get("definition_revision")
        if revision and not constant_time_compare(revision, self._revision):
            raise forms.ValidationError(EDIT_CONFLICT)
        return revision

    def _persist_definition(self, instance):
        if self.instance._state.adding:
            instance.save()
            return
        values = {name: getattr(instance, name) for name in DEFINITION_FIELDS}
        if values["check_interval"] != self._definition["check_interval"]:
            # Only reset an untouched idle schedule. A concurrent claim,
            # completion or Run now owns its newer runtime values.
            values["next_check_time"] = Case(
                When(
                    status="idle",
                    processing_started_at=self._claim,
                    next_check_time=self._schedule,
                    then=int(time()),
                ),
                default=F("next_check_time"),
                output_field=PositiveIntegerField(),
            )
        using = router.db_for_write(HealthCheck, instance=instance)
        with transaction.atomic(using=using):
            # Reserve SQLite's writer before the first read (see
            # ``delete_confirmed``). After a read, an agent write in between
            # fails the update at once with "database is locked"; a first
            # write waits for its turn.
            HealthCheck.objects.using(using).filter(pk=instance.pk).update(
                name=F("name")
            )
            candidates = current_definition_rows(
                instance, self._definition, using=using
            )
            changed = candidates.update(**values)
            if not changed:
                raise DefinitionConflict(EDIT_CONFLICT)
            instance.refresh_from_db(using=using)

    def save(self, commit=True):
        instance = super().save(commit=False)
        if commit:
            self._persist_definition(instance)
        return instance

    class Meta:
        model = HealthCheck
        fields = ["name", "service", "check_type", "url", "check_interval", "disabled"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g. Homepage Availability",
                }
            ),
            "service": forms.Select(attrs={"class": "form-control"}),
            "check_type": forms.Select(attrs={"class": "form-control"}),
            "url": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "https://example.com/api/health",
                }
            ),
            "check_interval": forms.Select(attrs={"class": "form-control"}),
            "disabled": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
        help_texts = {
            "name": "A descriptive name for this health check.",
            "check_type": "Select the type of health check to perform.",
            "url": "Enter the URL to check for HTTP health checks.",
            "check_interval": "Select how frequently this health check should run.",
            "disabled": "Check this box to temporarily disable this health check without deleting it.",
        }


class GenericHealthCheckForm(HealthCheckForm):
    """Form for unmapped health check types (legacy/custom types, etc.).

    This form preserves the existing check_type and data field without modification.
    It's used as a fallback for check types that don't have specialized forms yet.

    This prevents data loss when editing legacy or future check types before
    dedicated forms are implemented.

    For legacy check types (like 'custom'), the check_type field is made read-only
    so operators can still edit other fields (like 'disabled') without validation
    errors from the removed check_type choice.
    """

    # Supported check types - legacy types will show deprecation warning
    SUPPORTED_CHECK_TYPES = {
        CheckType.HTTP,
        CheckType.JSON_HTTP,
        CheckType.TCP,
        CheckType.PING,
        CheckType.DNS,
        CheckType.SMTP,
        CheckType.IMAP,
        CheckType.JSON_METRICS,
    }

    def __init__(self, *args, **kwargs):
        # Extract instance before calling super() to check legacy status
        instance = kwargs.get("instance")

        # Determine if this is a legacy check type BEFORE super().__init__
        self._legacy_check_type = None
        if instance and instance.pk:
            check_type = instance.check_type
            if check_type not in self.SUPPORTED_CHECK_TYPES:
                self._legacy_check_type = check_type

        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

        # Only apply legacy check_type handling for existing instances (not create)
        # This prevents ?type=custom URL parameter from creating new legacy checks
        if self._legacy_check_type:
            self.warnings.append(
                f"Check type '{self._legacy_check_type}' is deprecated and no longer supported. "
                "This check will produce ERROR results when run. "
                "Please disable or delete this check, or migrate to a supported type "
                "(http, json-http, tcp, ping, dns, smtp, imap, json-metrics)."
            )

            # Add the legacy check_type to choices so form validation passes
            # Make it display as deprecated and lock the field
            current_choices = list(self.fields["check_type"].choices)
            legacy_label = f"{self._legacy_check_type} (DEPRECATED)"
            current_choices.append((self._legacy_check_type, legacy_label))
            self.fields["check_type"].choices = current_choices

            # Set field.initial explicitly - this is what Django uses for disabled fields
            # when determining the bound value. Must be set AFTER choices are updated.
            self.fields["check_type"].initial = self._legacy_check_type

            # Also update form.initial dict for completeness
            self.initial["check_type"] = self._legacy_check_type

            # Mark field as disabled at the Django level (not just HTML attribute)
            # This ensures proper server-side handling when browser omits the field
            # Django will use the initial value as the bound value for disabled fields
            self.fields["check_type"].disabled = True

    def _get_validation_exclusions(self):
        """Override to exclude check_type from model validation for legacy instances.

        The model's check_type field has choices defined that don't include legacy
        types like 'custom'. To allow editing legacy instances without validation
        errors, we exclude check_type from model-level validation.
        """
        exclude = super()._get_validation_exclusions()
        if self._legacy_check_type:
            exclude.add("check_type")
        return exclude

    def clean_check_type(self):
        """Preserve legacy check_type even when field is disabled."""
        # When a field is disabled, browsers don't submit it, so cleaned_data
        # won't have the value. We need to preserve the instance's value.
        if self._legacy_check_type and self.instance.pk:
            return self._legacy_check_type
        return self.cleaned_data.get("check_type")

    def save(self, commit=True):
        instance = super().save(commit=False)

        # Preserve legacy check_type - disabled fields aren't submitted by browsers
        if self._legacy_check_type and self.instance.pk:
            instance.check_type = self._legacy_check_type

        # Preserve existing data field - don't modify it
        # TCP/Ping/Custom checks may store type-specific config here
        # that we don't want to lose when editing basic fields

        # Note: instance.data is already set from the database when editing,
        # or from model default ({}) when creating. We don't touch it.

        if commit:
            self._persist_definition(instance)

        return instance


class HttpHealthCheckForm(HealthCheckForm):
    """Form for HTTP and JSON-HTTP health checks.

    This form is used for both HTTP and JSON-HTTP check types. The target
    check_type is preserved from the instance when editing, or determined
    from initial data when creating.

    Has no fields beyond the base form. Options in ``data`` (timeout, retries,
    expected status, ...) are set outside the dashboard and kept on save.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Determine target check type
        # Priority: instance (editing) > POST data (form submission) > initial data (form display) > default
        if self.instance.pk and self.instance.check_type in (
            CheckType.HTTP,
            CheckType.JSON_HTTP,
        ):
            # Editing existing check - preserve its type (HTTP or JSON-HTTP)
            self._target_check_type = self.instance.check_type
        else:
            # Creating new check - check POST data first, then initial data
            check_type_from_data = self.data.get("check_type") if self.data else None
            check_type_from_initial = self.initial.get("check_type")

            if check_type_from_data in (CheckType.HTTP, CheckType.JSON_HTTP):
                # Use type from POST data (from hidden field in submitted form)
                self._target_check_type = check_type_from_data
            elif check_type_from_initial in (CheckType.HTTP, CheckType.JSON_HTTP):
                # Use type from initial data (GET request, will be rendered in form)
                self._target_check_type = check_type_from_initial
            else:
                # Fallback default to HTTP
                self._target_check_type = CheckType.HTTP

        # Force check_type to target type (prevents tampering to incompatible types like DNS)
        self.fields["check_type"].initial = self._target_check_type
        self.fields["check_type"].widget = forms.HiddenInput()

        # Customize url field for HTTP semantics
        self.fields["url"].label = "URL"
        self.fields["url"].help_text = "Full URL to check (e.g., https://example.com)"

        # Re-apply URL validation since model field is now CharField
        # More declarative than overriding clean_url()
        self.fields["url"].validators.append(URLValidator())

    def save(self, commit=True):
        instance = super().save(commit=False)

        # Explicitly set check_type to target type (prevents tampering, preserves JSON-HTTP)
        # This uses the type determined in __init__, not from POST data
        instance.check_type = self._target_check_type

        # The form shows none of the stored options (timeout, retries,
        # expected_status, follow_redirects, ...): instance.data stays as it is.

        if commit:
            self._persist_definition(instance)

        return instance


def _parse_verify_choice(value: Any) -> bool:
    return value != "false"


def _mail_tls_verify_field() -> forms.TypedChoiceField:
    """TLS verification selector for IMAP/SMTP checks.

    A select (rather than a checkbox) so that a submission that omits the
    field keeps verification on instead of silently turning it off.
    """
    return forms.TypedChoiceField(
        choices=[
            ("true", "Verify certificate and hostname (recommended)"),
            ("false", "Do not verify (self-signed certificates only)"),
        ],
        coerce=_parse_verify_choice,
        empty_value=None,  # missing -> None -> saved as verify=True
        initial="true",
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label="TLS Certificate Verification",
        help_text=(
            "Applies to implicit TLS and STARTTLS. Without verification the "
            "login password is exposed to man-in-the-middle attacks."
        ),
    )


class SmtpHealthCheckForm(HealthCheckForm):
    """Form for SMTP health checks.

    Adds SMTP-specific fields and validation.
    Handles serialization to/from HealthCheck.data JSONField.
    """

    # SMTP-specific fields (not in model, stored in data JSONField)
    host = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "mail.example.com"}
        ),
        label="SMTP Host",
        help_text="SMTP server hostname",
    )

    port = forms.IntegerField(
        initial=587,
        min_value=1,
        max_value=65535,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Port",
        help_text="SMTP port (587 for STARTTLS, 465 for implicit TLS, 25 for plain)",
    )

    tls_mode = forms.ChoiceField(
        choices=[
            ("starttls", "STARTTLS (port 587)"),
            ("implicit", "Implicit TLS (port 465)"),
            ("none", "None (port 25)"),
        ],
        initial="starttls",
        widget=forms.Select(attrs={"class": "form-control"}),
        label="TLS Mode",
        help_text="TLS encryption mode for the connection",
    )

    verify = _mail_tls_verify_field()

    username = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "user@example.com"}
        ),
        label="Username",
        help_text="SMTP authentication username (optional)",
    )

    password = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": "Leave blank to keep existing",
            }
        ),
        label="Password",
        help_text="SMTP authentication password (optional)",
    )

    from_addr = forms.EmailField(
        widget=forms.EmailInput(
            attrs={"class": "form-control", "placeholder": "monitor@example.com"}
        ),
        label="From Address",
        help_text="Sender email address for test messages",
    )

    to_addr = forms.EmailField(
        widget=forms.EmailInput(
            attrs={"class": "form-control", "placeholder": "test@example.com"}
        ),
        label="To Address",
        help_text="Recipient email address for test messages",
    )

    subject_prefix = forms.CharField(
        max_length=100,
        initial="[nyxmon]",
        widget=forms.TextInput(attrs={"class": "form-control"}),
        label="Subject Prefix",
        help_text="Prefix for test email subjects (used by IMAP check to find messages)",
    )

    timeout = forms.FloatField(
        initial=30.0,
        min_value=1.0,
        max_value=300.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Timeout (seconds)",
        help_text="Connection timeout in seconds",
    )

    retries = forms.IntegerField(
        initial=2,
        min_value=0,
        max_value=10,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Retries",
        help_text="Number of retry attempts on failure",
    )

    retry_delay = forms.FloatField(
        initial=5.0,
        min_value=0.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Retry Delay (seconds)",
        help_text="Delay between retry attempts",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Force check_type to SMTP
        self.fields["check_type"].initial = CheckType.SMTP
        self.fields["check_type"].widget = forms.HiddenInput()

        # Hide URL field; host is the source of truth
        self.fields["url"].required = False
        self.fields["url"].widget = forms.HiddenInput()
        if self.instance.pk and self.instance.url:
            self.fields["url"].initial = self.instance.url

        # If editing existing SMTP check, populate fields from data
        if self.instance.pk and self.instance.data:
            smtp_config = self.instance.data
            self.fields["host"].initial = smtp_config.get("host", "")
            self.fields["port"].initial = smtp_config.get("port", 587)
            self.fields["tls_mode"].initial = smtp_config.get("tls", "starttls")
            self.fields["verify"].initial = (
                "false" if smtp_config.get("verify", True) is False else "true"
            )
            self.fields["username"].initial = smtp_config.get("username", "")
            # Don't populate password - security best practice
            self.fields["from_addr"].initial = smtp_config.get("from_addr", "")
            self.fields["to_addr"].initial = smtp_config.get("to_addr", "")
            self.fields["subject_prefix"].initial = smtp_config.get(
                "subject_prefix", "[nyxmon]"
            )
            self.fields["timeout"].initial = smtp_config.get("timeout", 30.0)
            self.fields["retries"].initial = smtp_config.get("retries", 2)
            self.fields["retry_delay"].initial = smtp_config.get("retry_delay", 5.0)

    def clean_from_addr(self):
        return ascii_mail_address(self.cleaned_data["from_addr"])

    def clean_to_addr(self):
        return ascii_mail_address(self.cleaned_data["to_addr"])

    def clean(self):
        cleaned_data = super().clean()
        username = cleaned_data.get("username")
        password = cleaned_data.get("password")

        # If username is provided, password is required (unless editing and keeping existing)
        if username and not password:
            # Check if we're editing and have existing password
            if self.instance.pk and self.instance.data:
                existing_password = self.instance.data.get("password")
                if not existing_password:
                    self.add_error(
                        "password", "Password is required when username is provided"
                    )
                elif not _stored_mail_password_reusable(
                    self.instance.data,
                    cleaned_data,
                    tls_key="tls",
                    default_port=587,
                    default_tls="starttls",
                ):
                    self.add_error("password", STORED_PASSWORD_TARGET_ERROR)
            else:
                self.add_error(
                    "password", "Password is required when username is provided"
                )

        return cleaned_data

    def save(self, commit=True):
        # Save existing data before super().save() modifies instance
        existing_data = (
            self.instance.data.copy() if self.instance.pk and self.instance.data else {}
        )

        instance = super().save(commit=False)

        # Explicitly set check_type to prevent tampering
        instance.check_type = CheckType.SMTP

        # Build URL from host and port
        host = self.cleaned_data["host"]
        port = self.cleaned_data["port"]
        instance.url = host

        # Populate data JSONField from form fields
        instance.data = {
            "host": host,
            "port": port,
            "tls": self.cleaned_data["tls_mode"],
            "verify": self.cleaned_data.get("verify") is not False,
            "from_addr": self.cleaned_data["from_addr"],
            "to_addr": self.cleaned_data["to_addr"],
            "subject_prefix": self.cleaned_data["subject_prefix"],
            "timeout": self.cleaned_data["timeout"],
            "retries": self.cleaned_data["retries"],
            "retry_delay": self.cleaned_data["retry_delay"],
        }

        # Add optional auth fields
        if self.cleaned_data.get("username"):
            instance.data["username"] = self.cleaned_data["username"]

        # Handle password - keep existing if not provided. Without a username
        # nothing authenticates, so a stored password is dropped instead of
        # staying behind for a later edit to pick up.
        if self.cleaned_data.get("password"):
            instance.data["password"] = self.cleaned_data["password"]
        elif self.cleaned_data.get("username") and existing_data.get("password"):
            # Preserve existing password when editing (clean() checked the target)
            instance.data["password"] = existing_data["password"]

        instance.data = self._with_shared_data(instance.data)

        if commit:
            self._persist_definition(instance)

        return instance


class ImapHealthCheckForm(HealthCheckForm):
    """Form for IMAP health checks.

    Adds IMAP-specific fields and validation.
    Handles serialization to/from HealthCheck.data JSONField.
    """

    # IMAP-specific fields (not in model, stored in data JSONField)
    host = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "mail.example.com"}
        ),
        label="IMAP Host",
        help_text="IMAP server hostname (uses url field for display)",
    )

    port = forms.IntegerField(
        initial=993,
        min_value=1,
        max_value=65535,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Port",
        help_text="IMAP port (993 for implicit TLS, 143 for STARTTLS/plain)",
    )

    tls_mode = forms.ChoiceField(
        choices=[
            ("implicit", "Implicit TLS (port 993)"),
            ("starttls", "STARTTLS (port 143)"),
            ("none", "None (port 143)"),
        ],
        initial="implicit",
        widget=forms.Select(attrs={"class": "form-control"}),
        label="TLS Mode",
        help_text="TLS encryption mode for the connection",
    )

    verify = _mail_tls_verify_field()

    username = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "user@example.com"}
        ),
        label="Username",
        help_text="IMAP login username",
    )

    password = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": "Leave blank to keep existing",
            }
        ),
        label="Password",
        help_text="IMAP login password",
    )

    folder = forms.CharField(
        max_length=255,
        initial="INBOX",
        widget=forms.TextInput(attrs={"class": "form-control"}),
        label="Folder",
        help_text="IMAP folder to search for test messages",
    )

    search_subject = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "[nyxmon]"}
        ),
        label="Search Subject",
        help_text="Subject pattern to search for (should match SMTP subject prefix)",
    )

    max_age_minutes = forms.IntegerField(
        initial=30,
        min_value=1,
        max_value=1440,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Max Age (minutes)",
        help_text="Maximum age of messages to consider valid",
    )

    delete_after_check = forms.BooleanField(
        initial=True,
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        label="Delete After Check",
        help_text=(
            "Mark matched messages deleted after success; permanently remove only "
            "with UIDPLUS. Other servers retain them until mailbox-side cleanup."
        ),
    )

    no_recent_message_severity = forms.ChoiceField(
        choices=[
            ("critical", "Critical"),
            ("warning", "Warning"),
        ],
        initial="critical",
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label="No Recent Message Severity",
        help_text="Severity when no matching recent message is found",
    )

    timeout = forms.FloatField(
        initial=30.0,
        min_value=1.0,
        max_value=300.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Timeout (seconds)",
        help_text="Connection timeout in seconds",
    )

    retries = forms.IntegerField(
        initial=2,
        min_value=0,
        max_value=10,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Retries",
        help_text="Number of retry attempts on failure",
    )

    retry_delay = forms.FloatField(
        initial=10.0,
        min_value=0.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Retry Delay (seconds)",
        help_text="Delay between retry attempts",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Force check_type to IMAP
        self.fields["check_type"].initial = CheckType.IMAP
        self.fields["check_type"].widget = forms.HiddenInput()

        # Hide URL field - IMAP host/port is the source of truth
        self.fields["url"].required = False
        self.fields["url"].widget = forms.HiddenInput()
        if self.instance.pk and self.instance.url:
            self.fields["url"].initial = self.instance.url

        # If editing existing IMAP check, populate fields from data
        if self.instance.pk and self.instance.data:
            imap_config = self.instance.data
            # Host comes from url field parsing or direct storage
            if "host" in imap_config:
                self.fields["host"].initial = imap_config.get("host", "")
            self.fields["port"].initial = imap_config.get("port", 993)
            self.fields["tls_mode"].initial = imap_config.get("tls_mode", "implicit")
            self.fields["verify"].initial = (
                "false" if imap_config.get("verify", True) is False else "true"
            )
            self.fields["username"].initial = imap_config.get("username", "")
            # Don't populate password - security best practice
            self.fields["folder"].initial = imap_config.get("folder", "INBOX")
            self.fields["search_subject"].initial = imap_config.get(
                "search_subject", ""
            )
            self.fields["max_age_minutes"].initial = imap_config.get(
                "max_age_minutes", 30
            )
            self.fields["delete_after_check"].initial = imap_config.get(
                "delete_after_check", True
            )
            self.fields["no_recent_message_severity"].initial = imap_config.get(
                "no_recent_message_severity", "critical"
            )
            self.fields["timeout"].initial = imap_config.get("timeout", 30.0)
            self.fields["retries"].initial = imap_config.get("retries", 2)
            self.fields["retry_delay"].initial = imap_config.get("retry_delay", 10.0)

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")

        # Password is required for IMAP (unless editing and keeping existing)
        if not password:
            if self.instance.pk and self.instance.data:
                existing_password = self.instance.data.get("password")
                if not existing_password:
                    self.add_error("password", "Password is required")
                elif not _stored_mail_password_reusable(
                    self.instance.data,
                    cleaned_data,
                    tls_key="tls_mode",
                    default_port=993,
                    default_tls="implicit",
                ):
                    self.add_error("password", STORED_PASSWORD_TARGET_ERROR)
            else:
                self.add_error("password", "Password is required")

        return cleaned_data

    def save(self, commit=True):
        # Save existing data before super().save() modifies instance
        existing_data = (
            self.instance.data.copy() if self.instance.pk and self.instance.data else {}
        )

        instance = super().save(commit=False)

        # Explicitly set check_type to prevent tampering
        instance.check_type = CheckType.IMAP

        # Build URL from host and port
        host = self.cleaned_data["host"]
        port = self.cleaned_data["port"]
        instance.url = host

        # Populate data JSONField from form fields
        instance.data = {
            "host": host,
            "port": port,
            "tls_mode": self.cleaned_data["tls_mode"],
            "verify": self.cleaned_data.get("verify") is not False,
            "username": self.cleaned_data["username"],
            "folder": self.cleaned_data["folder"],
            "search_subject": self.cleaned_data["search_subject"],
            "max_age_minutes": self.cleaned_data["max_age_minutes"],
            "delete_after_check": self.cleaned_data["delete_after_check"],
            "no_recent_message_severity": self.cleaned_data.get(
                "no_recent_message_severity"
            )
            or "critical",
            "timeout": self.cleaned_data["timeout"],
            "retries": self.cleaned_data["retries"],
            "retry_delay": self.cleaned_data["retry_delay"],
        }

        # Handle password - keep existing if not provided
        if self.cleaned_data.get("password"):
            instance.data["password"] = self.cleaned_data["password"]
        elif existing_data.get("password"):
            # Preserve existing password when editing
            instance.data["password"] = existing_data["password"]

        instance.data = self._with_shared_data(instance.data)

        if commit:
            self._persist_definition(instance)

        return instance


STARTTLS_PROTOCOL_BY_PORT: dict[int, str] = {
    25: "smtp",
    587: "smtp",
    143: "imap",
    4190: "sieve",
}
STARTTLS_PROTOCOL_NAMES = {"smtp": "SMTP", "imap": "IMAP", "sieve": "ManageSieve"}


class TcpHealthCheckForm(HealthCheckForm):
    """Form for TCP health checks.

    Adds TCP-specific fields and validation.
    Handles serialization to/from HealthCheck.data JSONField.
    """

    host = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "mail.example.com"}
        ),
        label="Host",
        help_text="Hostname or IP address to connect to",
    )

    port = forms.IntegerField(
        initial=443,
        min_value=1,
        max_value=65535,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Port",
        help_text="TCP port to connect to",
    )

    tls_mode = forms.ChoiceField(
        choices=[
            ("none", "None"),
            ("implicit", "Implicit TLS"),
            ("starttls", "STARTTLS"),
        ],
        initial="none",
        widget=forms.Select(attrs={"class": "form-control"}),
        label="TLS Mode",
        help_text="TLS negotiation mode; use STARTTLS for ports like 25/587/143/4190",
    )

    starttls_protocol = forms.ChoiceField(
        choices=[
            ("auto", "Auto-detect from port"),
            ("smtp", "SMTP (greeting, EHLO, STARTTLS)"),
            ("imap", "IMAP (greeting, a1 STARTTLS)"),
            ("sieve", "ManageSieve (capabilities, STARTTLS)"),
            ("generic", "Generic (send STARTTLS immediately)"),
        ],
        initial="auto",
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label="STARTTLS Protocol",
        help_text=(
            "Dialogue to run before the TLS upgrade (STARTTLS only). Auto picks "
            "SMTP for ports 25/587, IMAP for 143, ManageSieve for 4190 and "
            "generic otherwise."
        ),
    )

    connect_timeout = forms.FloatField(
        initial=10.0,
        min_value=1.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Connect Timeout (seconds)",
        help_text="Timeout for establishing the TCP connection",
    )

    tls_handshake_timeout = forms.FloatField(
        initial=10.0,
        min_value=1.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="TLS Handshake Timeout (seconds)",
        help_text="Timeout for TLS negotiation (when TLS is enabled)",
    )

    retries = forms.IntegerField(
        initial=1,
        min_value=0,
        max_value=10,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Retries",
        help_text="Number of retry attempts on failure",
    )

    retry_delay = forms.FloatField(
        initial=0.0,
        min_value=0.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Retry Delay (seconds)",
        help_text="Delay between retry attempts",
    )

    check_cert_expiry = forms.BooleanField(
        initial=False,
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        label="Check Certificate Expiry",
        help_text="Validate TLS certificate expiry (TLS only)",
    )

    min_cert_days = forms.IntegerField(
        initial=14,
        min_value=0,
        max_value=365,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Min Certificate Days",
        help_text="Fail when certificate expires sooner than this",
    )

    sni = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "mail.example.com"}
        ),
        label="SNI Hostname",
        help_text="Optional SNI override for TLS connections",
    )

    verify = forms.BooleanField(
        initial=True,
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        label="Verify TLS Certificates",
        help_text="Disable only for debugging",
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        # Force check_type to TCP
        self.fields["check_type"].initial = CheckType.TCP
        self.fields["check_type"].widget = forms.HiddenInput()

        # Hide URL field; host is the source of truth
        self.fields["url"].required = False
        self.fields["url"].widget = forms.HiddenInput()
        if self.instance.pk and self.instance.url:
            self.fields["url"].initial = self.instance.url

        if self.instance.pk and self.instance.data:
            tcp_config = self.instance.data
            self.fields["host"].initial = tcp_config.get("host") or self.instance.url
            self.fields["port"].initial = tcp_config.get("port", 443)
            self.fields["tls_mode"].initial = tcp_config.get("tls_mode", "none")
            if tcp_config.get("tls_mode") == "starttls":
                # Checks saved before the protocol option ran the generic probe.
                self.fields["starttls_protocol"].initial = (
                    tcp_config.get("starttls_protocol") or "generic"
                )
            self.fields["connect_timeout"].initial = tcp_config.get(
                "connect_timeout", 10.0
            )
            self.fields["tls_handshake_timeout"].initial = tcp_config.get(
                "tls_handshake_timeout", 10.0
            )
            self.fields["retries"].initial = tcp_config.get("retries", 1)
            self.fields["retry_delay"].initial = tcp_config.get("retry_delay", 0.0)
            self.fields["check_cert_expiry"].initial = tcp_config.get(
                "check_cert_expiry", False
            )
            self.fields["min_cert_days"].initial = tcp_config.get("min_cert_days", 14)
            self.fields["sni"].initial = tcp_config.get("sni", "")
            self.fields["verify"].initial = tcp_config.get("verify", True)

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        self.warnings: list[str] = []

        tls_mode = cleaned_data.get("tls_mode")
        port = cleaned_data.get("port")

        if tls_mode == "none":
            cleaned_data["check_cert_expiry"] = False

        if tls_mode == "starttls":
            port_protocol = (
                STARTTLS_PROTOCOL_BY_PORT.get(port) if isinstance(port, int) else None
            )
            protocol = cleaned_data.get("starttls_protocol") or "auto"
            if protocol == "auto":
                protocol = port_protocol or "generic"
            cleaned_data["starttls_protocol"] = protocol

            if protocol == "generic":
                self.warnings.append(
                    "Generic STARTTLS sends STARTTLS immediately and only suits "
                    "custom protocols. Choose SMTP, IMAP or ManageSieve for mail "
                    "servers, which greet first and expect their own dialogue."
                )
                if port_protocol:
                    name = STARTTLS_PROTOCOL_NAMES[port_protocol]
                    self.warnings.append(
                        f"Port {port} normally speaks {name}; a generic STARTTLS "
                        "check will likely fail even if the service is healthy. "
                        f"Select the {name} protocol."
                    )
        else:
            cleaned_data["starttls_protocol"] = None

        return cleaned_data

    def save(self, commit: bool = True) -> HealthCheck:
        instance = super().save(commit=False)
        instance.check_type = CheckType.TCP

        host = self.cleaned_data["host"]
        instance.url = host

        data = {
            "host": host,
            "port": self.cleaned_data["port"],
            "tls_mode": self.cleaned_data["tls_mode"],
            "connect_timeout": self.cleaned_data["connect_timeout"],
            "tls_handshake_timeout": self.cleaned_data["tls_handshake_timeout"],
            "retries": self.cleaned_data["retries"],
            "retry_delay": self.cleaned_data["retry_delay"],
            "check_cert_expiry": self.cleaned_data["check_cert_expiry"],
            "min_cert_days": self.cleaned_data["min_cert_days"],
            "verify": self.cleaned_data["verify"],
        }

        if self.cleaned_data["tls_mode"] == "starttls":
            protocol = self.cleaned_data["starttls_protocol"]
            data["starttls_protocol"] = protocol
            data["starttls_command"] = "STARTTLS\r\n"
            previous = instance.data if isinstance(instance.data, dict) else {}
            if protocol == "generic":
                # The form does not expose the generic-only options; keep
                # values set through the API so an edit cannot drop them.
                if previous.get("starttls_command"):
                    data["starttls_command"] = previous["starttls_command"]
                if previous.get("starttls_read_greeting"):
                    data["starttls_read_greeting"] = True

        if self.cleaned_data.get("sni"):
            data["sni"] = self.cleaned_data["sni"]

        instance.data = self._with_shared_data(data)

        if commit:
            self._persist_definition(instance)
        return instance


class PingHealthCheckForm(HealthCheckForm):
    """Form for ICMP ping health checks.

    The target host is stored in ``HealthCheck.url``; timeout, count and
    interval are stored in ``HealthCheck.data``.
    """

    host = forms.CharField(
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "192.168.1.1 or nas.local"}
        ),
        label="Host",
        help_text="Host name or IP address to ping",
    )

    timeout = forms.FloatField(
        initial=5.0,
        min_value=0.1,
        max_value=PingCheckConfig.MAX_TIMEOUT,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
        label="Timeout per Attempt (seconds)",
        help_text="How long to wait for each echo reply",
    )

    count = forms.IntegerField(
        initial=3,
        min_value=1,
        max_value=PingCheckConfig.MAX_COUNT,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Attempts",
        help_text="Echo requests per run; the check passes if any reply arrives",
    )

    interval = forms.FloatField(
        initial=1.0,
        min_value=0.0,
        max_value=PingCheckConfig.MAX_INTERVAL,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
        label="Interval (seconds)",
        help_text="Pause between attempts",
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        self.fields["check_type"].initial = CheckType.PING
        self.fields["check_type"].widget = forms.HiddenInput()

        # Host is the source of truth for the URL field.
        self.fields["url"].required = False
        self.fields["url"].widget = forms.HiddenInput()

        if self.instance.pk:
            data = self.instance.data if isinstance(self.instance.data, dict) else {}
            self.fields["host"].initial = data.get("host") or self.instance.url
            self.fields["timeout"].initial = data.get("timeout", 5.0)
            self.fields["count"].initial = data.get("count", 3)
            self.fields["interval"].initial = data.get("interval", 1.0)

    def clean_host(self) -> str:
        host = normalize_ping_target(self.cleaned_data.get("host"))
        if host is None:
            raise forms.ValidationError(
                "Enter a host name or IP address without spaces or a leading '-'."
            )
        return host

    def clean_check_type(self) -> str:
        return CheckType.PING

    def save(self, commit: bool = True) -> HealthCheck:
        instance = super().save(commit=False)
        instance.check_type = CheckType.PING
        instance.url = self.cleaned_data["host"]

        existing = instance.data if isinstance(instance.data, dict) else {}
        data = {key: value for key, value in existing.items() if key != "host"}
        data.update(
            {
                "timeout": self.cleaned_data["timeout"],
                "count": self.cleaned_data["count"],
                "interval": self.cleaned_data["interval"],
            }
        )
        instance.data = data

        if commit:
            self._persist_definition(instance)
        return instance


# Evaluation work the Rust agent admits for json-metrics rules
# (agent-rs nyxmon-core config/json_metrics.rs `admit_work`); kept in step so
# the form refuses configurations the agent would always reject.
MAX_METRIC_CHECKS = 256
MAX_METRIC_PATH_BYTES = 16_384
MAX_METRIC_VALUE_BYTES = 65_536
MAX_METRIC_VALUE_NODES = 8192
MAX_METRIC_VALUE_DEPTH = 64
METRIC_WORK_ERROR = "metric checks exceed the evaluation work limit"
_I64_MIN, _I64_MAX = -(2**63), 2**63 - 1


def _metric_value_work(value: Any, depth: int, budget: dict[str, int]) -> bool:
    if depth > MAX_METRIC_VALUE_DEPTH or budget["nodes"] == 0:
        return False
    budget["nodes"] -= 1
    if isinstance(value, str):
        size = len(value.encode("utf-8", "surrogatepass"))
    elif isinstance(value, bool) or value is None or isinstance(value, float):
        size = 8
    elif isinstance(value, int):
        size = 8 if _I64_MIN <= value <= _I64_MAX else abs(value).bit_length()
    elif isinstance(value, list):
        return all(_metric_value_work(item, depth + 1, budget) for item in value)
    elif isinstance(value, dict):
        for key, item in value.items():
            key_bytes = len(str(key).encode("utf-8", "surrogatepass"))
            if key_bytes > budget["bytes"]:
                return False
            budget["bytes"] -= key_bytes
            if not _metric_value_work(item, depth + 1, budget):
                return False
        return True
    else:
        size = 8
    if size > budget["bytes"]:
        return False
    budget["bytes"] -= size
    return True


def metric_checks_within_work_limit(checks: list[Any]) -> bool:
    """Mirror of the Rust agent's json-metrics rule admission."""
    if len(checks) > MAX_METRIC_CHECKS:
        return False
    paths = MAX_METRIC_PATH_BYTES
    budget = {"bytes": MAX_METRIC_VALUE_BYTES, "nodes": MAX_METRIC_VALUE_NODES}
    for entry in checks:
        if not isinstance(entry, dict):
            continue
        for key in ("path", "value"):
            if key not in entry:
                continue
            value = entry[key]
            if key == "path" and isinstance(value, str):
                size = len(value.encode("utf-8", "surrogatepass"))
                if size > paths:
                    return False
                paths -= size
            elif not _metric_value_work(value, 0, budget):
                return False
    return True


def metric_checks_error(checks: list[Any]) -> str | None:
    """Why the agent would refuse these rules, or ``None``.

    The agent parses all rules before the request, so one bad rule turns
    every run into a ``configuration_error``.
    """
    if not checks:
        return "Enter at least one check"
    if not metric_checks_within_work_limit(checks):
        return METRIC_WORK_ERROR
    for number, entry in enumerate(checks, start=1):
        if not isinstance(entry, dict):
            return f"Check {number} must be a JSON object"
        path = entry.get("path")
        if not isinstance(path, str) or not path:
            return f"Check {number} needs a path"
        for key, allowed in (
            ("op", ALLOWED_OPERATORS),
            ("severity", ALLOWED_SEVERITIES),
        ):
            value = entry.get(key)
            if not isinstance(value, str) or value not in allowed:
                return (
                    f"Check {number}: {key} must be one of {', '.join(sorted(allowed))}"
                )
    return None


class JsonMetricsHealthCheckForm(HealthCheckForm):
    """Form for JSON metrics health checks.

    Stores configuration in HealthCheck.data JSONField.
    """

    url = forms.CharField(
        max_length=512,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "http://host:9100/.well-known/health",
            }
        ),
        label="URL",
        help_text="JSON health endpoint URL",
    )

    auth_username = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "nyxmon"}
        ),
        label="Auth Username",
        help_text="Optional HTTP Basic Auth username",
    )

    auth_password = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": "Leave blank to keep existing",
            }
        ),
        label="Auth Password",
        help_text="Optional HTTP Basic Auth password",
    )

    timeout = forms.FloatField(
        initial=10.0,
        min_value=1.0,
        max_value=120.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Timeout (seconds)",
        help_text="HTTP request timeout in seconds",
    )

    retries = forms.IntegerField(
        initial=1,
        min_value=0,
        max_value=10,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label="Retries",
        help_text="Number of retry attempts on failure",
    )

    retry_delay = forms.FloatField(
        initial=2.0,
        min_value=0.0,
        max_value=60.0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
        label="Retry Delay (seconds)",
        help_text="Delay between retry attempts",
    )

    checks_json = forms.CharField(
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 8,
                "placeholder": """[
  {"path": "$.mail.queue_total", "op": "<", "value": 100, "severity": "warning"},
  {"path": "$.mail.queue_total", "op": "<", "value": 500, "severity": "critical"}
]""",
            }
        ),
        label="Checks (JSON)",
        help_text="JSON array of threshold checks (path/op/value/severity).",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Force check_type to JSON_METRICS
        self.fields["check_type"].initial = CheckType.JSON_METRICS
        self.fields["check_type"].widget = forms.HiddenInput()

        if self.instance.pk and self.instance.data:
            cfg = self.instance.data
            self.fields["url"].initial = cfg.get("url", self.instance.url)
            auth = cfg.get("auth") or {}
            self.fields["auth_username"].initial = auth.get("username", "")
            # Don't populate password (keep existing)
            self.fields["timeout"].initial = cfg.get("timeout", 10.0)
            self.fields["retries"].initial = cfg.get("retries", 1)
            self.fields["retry_delay"].initial = cfg.get("retry_delay", 2.0)
            checks = cfg.get("checks", [])
            try:
                self.fields["checks_json"].initial = json.dumps(checks, indent=2)
            except Exception:
                self.fields["checks_json"].initial = "[]"

    def clean(self):
        cleaned_data = super().clean()
        self.warnings: list[str] = []

        raw_checks = cleaned_data.get("checks_json", "")
        try:
            checks = json.loads(raw_checks)
        except Exception as exc:
            self.add_error("checks_json", f"Invalid JSON: {exc}")
            return cleaned_data

        if not isinstance(checks, list):
            self.add_error("checks_json", "Checks must be a JSON array")
            return cleaned_data

        checks_error = metric_checks_error(checks)
        if checks_error is not None:
            self.add_error("checks_json", checks_error)
            return cleaned_data

        cleaned_data["_checks"] = checks

        username = cleaned_data.get("auth_username") or ""
        password = cleaned_data.get("auth_password") or ""
        if bool(username) != bool(password):
            if self.instance.pk and self.instance.data and username and not password:
                # allow "username set, keep existing password" on edit, but
                # only towards the origin the password was stored for
                existing_auth = self.instance.data.get("auth") or {}
                stored_url = self.instance.data.get("url") or self.instance.url
                if existing_auth.get("username") != username or not existing_auth.get(
                    "password"
                ):
                    self.add_error(
                        "auth_password",
                        "Enter the password: none is stored for this username",
                    )
                elif "url" in cleaned_data:
                    stored_target = _url_password_target(stored_url)
                    if stored_target is None or stored_target != _url_password_target(
                        cleaned_data["url"]
                    ):
                        self.add_error("auth_password", STORED_PASSWORD_TARGET_ERROR)
            else:
                self.add_error(
                    "auth_password",
                    "Provide both username and password for Basic Auth",
                )

        return cleaned_data

    def save(self, commit=True):
        existing_data = (
            self.instance.data.copy() if self.instance.pk and self.instance.data else {}
        )
        instance = super().save(commit=False)
        instance.check_type = CheckType.JSON_METRICS

        url = self.cleaned_data["url"]
        instance.url = url

        data = {
            "url": url,
            "timeout": self.cleaned_data["timeout"],
            "retries": self.cleaned_data["retries"],
            "retry_delay": self.cleaned_data["retry_delay"],
            "checks": self.cleaned_data.get("_checks", []),
        }

        username = self.cleaned_data.get("auth_username") or ""
        password = self.cleaned_data.get("auth_password") or ""
        if username:
            data["auth"] = {"username": username}
            if password:
                data["auth"]["password"] = password
            else:
                existing_auth = (
                    (existing_data.get("auth") or {}) if existing_data else {}
                )
                if existing_auth.get("username") == username and existing_auth.get(
                    "password"
                ):
                    data["auth"]["password"] = existing_auth["password"]

        # The form has no field for the body cap; keep a value set in the
        # stored JSON instead of silently resetting it to the default.
        if "max_body_bytes" in existing_data:
            data["max_body_bytes"] = existing_data["max_body_bytes"]

        instance.data = self._with_shared_data(data)

        if commit:
            self._persist_definition(instance)
        return instance


def clean_dns_server_address(value: str) -> str:
    """Return the canonical text of a DNS server address, zone included.

    Unlike ``GenericIPAddressField`` this keeps the ``%zone`` of a scoped
    IPv6 address (``fe80::1%en0``), which a link-local server needs. Only
    printable ASCII without whitespace is accepted, so no control character
    reaches the agent's socket calls.

    Raises:
        forms.ValidationError: If ``value`` is not an IP address.
    """
    error = forms.ValidationError(f"Invalid IP address: {value}")
    if not (value.isascii() and value.isprintable()) or any(
        char.isspace() for char in value
    ):
        raise error
    try:
        return ipaddress.ip_address(value).compressed
    except ValueError:
        raise error from None


class DnsHealthCheckForm(HealthCheckForm):
    """Form for DNS health checks.

    Adds DNS-specific fields and validation.
    Handles serialization to/from HealthCheck.data JSONField.
    """

    # DNS-specific fields (not in model, stored in data JSONField)
    expected_ips = forms.CharField(
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": "form-control",
                "placeholder": "192.168.1.100\n192.168.1.101",
            }
        ),
        required=True,  # Required for DNS checks
        label="Expected IP Addresses",
        help_text="Enter expected IP addresses, one per line (literal IPs only)",
    )

    dns_server = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "8.8.8.8"}
        ),
        label="DNS Server",
        help_text="DNS server to query (leave blank for system default)",
    )

    fallback_dns_servers = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "class": "form-control",
                "placeholder": "192.0.2.53",
            }
        ),
        label="Fallback DNS Servers",
        help_text=(
            "Asked in order only when the DNS server above times out or cannot "
            "be reached; one IP address per line. A wrong answer or NXDOMAIN "
            "stays an error. The result warns when a fallback answered."
        ),
    )

    source_ip = forms.GenericIPAddressField(
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "192.168.1.50"}
        ),
        label="Source IP Address",
        help_text="Source IP address to bind for the query (for split-horizon DNS testing)",
    )

    query_type = forms.ChoiceField(
        choices=[
            ("A", "A (IPv4 Address)"),
            ("AAAA", "AAAA (IPv6 Address)"),
            # Future: MX, TXT, CNAME, NS, SOA, PTR
            # Requires record-type-specific matching logic
        ],
        initial="A",
        required=True,
        widget=forms.Select(attrs={"class": "form-control"}),
        label="Query Type",
        help_text="Initial implementation supports A and AAAA records only",
    )

    timeout = forms.FloatField(
        required=True,  # Must not be None - causes validation crash
        initial=5.0,
        min_value=0.1,
        max_value=60.0,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "step": "0.1",
                # Note: Don't hard-code 'value' here - it breaks editing
                # Let the field's initial/bound data drive the value
            }
        ),
        label="Timeout (seconds)",
        help_text="Query timeout in seconds (default: 5.0)",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Force check_type to DNS
        self.fields["check_type"].initial = CheckType.DNS
        self.fields["check_type"].widget = forms.HiddenInput()

        # Customize url field for DNS semantics
        self.fields["url"].label = "Domain"
        self.fields[
            "url"
        ].help_text = (
            "Domain name to query (e.g., müller.example; saved in its xn-- form)"
        )
        self.fields["url"].widget.attrs["placeholder"] = "example.com"

        # If editing existing DNS check, populate DNS fields from data
        if self.instance.pk and self.instance.data:
            dns_config = self.instance.data
            self.fields["expected_ips"].initial = "\n".join(
                dns_config.get("expected_ips", [])
            )
            self.fields["dns_server"].initial = dns_config.get("dns_server")
            dns_servers = dns_config.get("dns_servers")
            if isinstance(dns_servers, list) and dns_servers:
                self._uses_dns_servers = True
                self.fields["dns_server"].initial = dns_servers[0]
                self.fields["fallback_dns_servers"].initial = "\n".join(
                    str(server) for server in dns_servers[1:]
                )
            self.fields["source_ip"].initial = dns_config.get("source_ip")
            self.fields["query_type"].initial = dns_config.get("query_type", "A")
            self.fields["timeout"].initial = dns_config.get("timeout", 5.0)

    def clean_url(self):
        return ascii_domain(self.cleaned_data["url"])

    def clean_expected_ips(self):
        """Parse and validate expected IPs.

        Returns:
            List of literal IP address strings

        Raises:
            ValidationError: If any IP is invalid

        Note:
            Only literal IP addresses supported. CIDR ranges and wildcards
            are not supported in initial implementation.
        """
        value = self.cleaned_data.get("expected_ips", "")
        if not value:
            raise forms.ValidationError(
                "Expected IP addresses are required for DNS checks"
            )

        # Split by newlines and filter empty lines
        ips = [line.strip() for line in value.split("\n") if line.strip()]

        # Validate each IP address (literal only, no CIDR/wildcards) and store
        # its canonical text, so the stored value reads like the DNS answer.
        validated_ips = []
        for ip in ips:
            try:
                # This will raise ValidationError if invalid
                forms.GenericIPAddressField().clean(ip)
                validated_ips.append(ipaddress.ip_address(ip).compressed)
            except (forms.ValidationError, ValueError):
                raise forms.ValidationError(
                    f"Invalid IP address: {ip}. "
                    "Only literal IP addresses supported (no CIDR ranges or wildcards)."
                )

        return validated_ips

    def clean_dns_server(self):
        """Validate the DNS server like the agent does (``ipaddress``)."""
        value = (self.cleaned_data.get("dns_server") or "").strip()
        return clean_dns_server_address(value) if value else None

    #: Whether the edited check stores its servers as ``dns_servers``; such a
    #: check keeps the list form on save, even with a single server.
    _uses_dns_servers = False

    def clean_fallback_dns_servers(self):
        """Parse the fallback DNS servers, one IP address per line."""
        value = self.cleaned_data.get("fallback_dns_servers") or ""
        servers = []
        for line in value.split("\n"):
            server = line.strip()
            if server:
                servers.append(clean_dns_server_address(server))
        return servers

    def clean_query_type(self):
        """Validate query type is supported."""
        query_type = self.cleaned_data.get("query_type")
        if query_type not in ("A", "AAAA"):
            raise forms.ValidationError(
                f"Query type {query_type} not supported in initial implementation. "
                "Only A and AAAA records supported."
            )
        return query_type

    def clean(self):
        """Reject expected IPs of the wrong family for the query type."""
        cleaned_data = super().clean()
        expected_ips = cleaned_data.get("expected_ips")
        query_type = cleaned_data.get("query_type")
        if expected_ips and query_type:
            for ip in expected_ips:
                error = expected_ip_error(ip, query_type)
                if error is not None:
                    self.add_error("expected_ips", error)
                    break
        fallbacks = cleaned_data.get("fallback_dns_servers")
        if fallbacks:
            if not cleaned_data.get("dns_server") and "dns_server" not in self.errors:
                self.add_error(
                    "fallback_dns_servers",
                    "Fallback DNS servers need a DNS server to fall back from",
                )
            elif len(fallbacks) + 1 > MAX_DNS_SERVERS:
                self.add_error(
                    "fallback_dns_servers",
                    f"At most {MAX_DNS_SERVERS - 1} fallback DNS servers",
                )
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)

        # Explicitly set check_type to prevent tampering
        # Hidden field in form doesn't prevent crafted POST from changing it
        instance.check_type = CheckType.DNS

        # Populate data JSONField from DNS form fields
        instance.data = {
            "expected_ips": self.cleaned_data["expected_ips"],
            "query_type": self.cleaned_data["query_type"],
            "timeout": self.cleaned_data["timeout"],
        }

        # Add optional fields only if provided. With fallbacks the servers are
        # stored as the ordered dns_servers list instead of dns_server.
        fallbacks = self.cleaned_data.get("fallback_dns_servers")
        if self.cleaned_data.get("dns_server") and (
            fallbacks or self._uses_dns_servers
        ):
            instance.data["dns_servers"] = [self.cleaned_data["dns_server"], *fallbacks]
        elif self.cleaned_data.get("dns_server"):
            instance.data["dns_server"] = self.cleaned_data["dns_server"]

        if self.cleaned_data.get("source_ip"):
            instance.data["source_ip"] = self.cleaned_data["source_ip"]

        instance.data = self._with_shared_data(instance.data)

        if commit:
            self._persist_definition(instance)

        return instance
