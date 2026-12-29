from datetime import timedelta

from django.db import models
from django.utils import timezone

from nyxmon.domain import ResultStatus, StatusChoices, CheckStatus, CheckType


RECENT_RESULT_ORDERING = ("-created_at", "-id")
STATUS_RESULT_LIMIT = 5

#: A result stamped this far ahead of the web app's clock is not trusted: the
#: clock has stepped back since, and the result proves nothing current.
FUTURE_TOLERANCE = timedelta(seconds=60)


def newest_results(results):
    """Order a result queryset newest first for everything that means "now".

    Leaves out results stamped more than :data:`FUTURE_TOLERANCE` ahead. They
    would hide every later result until the old time is reached again.
    """
    return results.filter(created_at__lte=timezone.now() + FUTURE_TOLERANCE).order_by(
        *RECENT_RESULT_ORDERING
    )


class Service(models.Model):
    name: models.CharField = models.CharField("Service Name", max_length=255)

    class Meta:
        db_table = "service"

    def __str__(self):
        return self.name

    def get_status(self):
        """
        Calculate the overall status of the service based on its enabled checks.

        A disabled check keeps its last sample until retention removes it, so
        neither that sample nor the later absence of results is current. A
        service without an enabled check is UNKNOWN. The dashboard's
        ``service-card.js`` applies the same rules to the cards on the page.
        """
        # Set only on status pages' request-local prefetched instances.
        if hasattr(self, "dashboard_status"):
            return self.dashboard_status
        # Filter in Python: status pages pass a prefetched healthcheck_set.
        statuses = [
            check.get_status()
            for check in self.healthcheck_set.all()
            if not check.disabled
        ]

        if not statuses:
            return StatusChoices.UNKNOWN

        if StatusChoices.FAILED in statuses:
            return StatusChoices.FAILED

        if StatusChoices.WARNING in statuses or StatusChoices.RECOVERING in statuses:
            return StatusChoices.WARNING

        if all(status == StatusChoices.PASSED for status in statuses):
            return StatusChoices.PASSED

        if all(status == StatusChoices.UNKNOWN for status in statuses):
            return StatusChoices.UNKNOWN

        return StatusChoices.WARNING


class HealthCheck(models.Model):
    CHECK_TYPE_CHOICES = [
        (CheckType.HTTP, "HTTP"),
        (CheckType.JSON_HTTP, "JSON-HTTP"),
        (CheckType.TCP, "TCP"),
        (CheckType.PING, "Ping"),
        (CheckType.DNS, "DNS"),
        (CheckType.SMTP, "SMTP"),
        (CheckType.IMAP, "IMAP"),
        (CheckType.JSON_METRICS, "JSON Metrics"),
    ]

    INTERVAL_CHOICES = [
        (30, "30 seconds"),
        (60, "1 minute"),
        (300, "5 minutes"),
        (900, "15 minutes"),
        (1800, "30 minutes"),
        (3600, "1 hour"),
        (86400, "1 day"),
    ]

    STATUS_CHOICES = [
        (CheckStatus.IDLE, "Idle"),
        (CheckStatus.PROCESSING, "Processing"),
    ]

    name: models.CharField = models.CharField(
        "Check Name",
        max_length=255,
        help_text="A descriptive name for this health check",
    )
    service: models.ForeignKey = models.ForeignKey(Service, on_delete=models.CASCADE)
    check_type: models.CharField = models.CharField(
        "Check Type", max_length=20, choices=CHECK_TYPE_CHOICES, default="http"
    )
    url: models.CharField = models.CharField(
        "URL / Domain",
        max_length=512,
        help_text="Enter URL for HTTP checks or domain name for DNS checks",
    )
    check_interval: models.IntegerField = models.IntegerField(
        "Check Interval",
        choices=INTERVAL_CHOICES,
        default=300,
        help_text="How often this health check should be performed",
    )
    status: models.CharField = models.CharField(
        "Status",
        max_length=10,
        choices=STATUS_CHOICES,
        default=CheckStatus.IDLE,
    )
    next_check_time: models.PositiveIntegerField = models.PositiveIntegerField(
        "Next Check Time", default=0, help_text="Unix timestamp of the next check"
    )
    processing_started_at: models.PositiveIntegerField = models.PositiveIntegerField(
        "Processing Started At",
        default=0,
        help_text="Unix timestamp when the check started processing",
    )
    claim_generation: models.CharField = models.CharField(
        max_length=32,
        default="",
        db_default="",
        blank=True,
        editable=False,
        help_text="Opaque generation of the last claim; timestamps only control expiry",
    )
    disabled: models.BooleanField = models.BooleanField(
        "Disabled",
        default=False,
        help_text="If checked, this health check will not be executed",
    )
    data = models.JSONField(
        "Configuration Data",
        default=dict,
        blank=True,
        help_text="Check-type-specific configuration (e.g., DNS parameters)",
    )

    class Meta:
        db_table = "health_check"

    def __str__(self):
        return f"{self.name} ({self.get_check_type_display()} Check {self.id})"

    def get_status(self):
        """
        Calculate status from five recent results, newest timestamp then id first.
        """
        # Set only on status pages' request-local prefetched instances.
        if hasattr(self, "dashboard_status"):
            return self.dashboard_status
        # Use recent_results if available (set by status-page views)
        # Otherwise, query the database
        if hasattr(self, "recent_results"):
            recent_results = self.recent_results
        else:
            # Get the 5 most recent results
            recent_results = newest_results(self.results)[:STATUS_RESULT_LIMIT]

        if not recent_results:
            return StatusChoices.UNKNOWN

        latest_result = recent_results[0] if recent_results else None

        if not latest_result:
            return StatusChoices.UNKNOWN

        # Check for Failed status (the latest result is error - critical failures)
        if latest_result.status == ResultStatus.ERROR:
            return StatusChoices.FAILED

        # Check for Warning status (the latest result is warning - non-critical failures)
        if latest_result.status == ResultStatus.WARNING:
            return StatusChoices.WARNING

        # Check for Passed status (all recent results are OK)
        if all(result.status == ResultStatus.OK for result in recent_results):
            return StatusChoices.PASSED

        # Check for Recovering status (latest is OK but there were recent errors/warnings)
        if latest_result.status == ResultStatus.OK and any(
            result.status in (ResultStatus.ERROR, ResultStatus.WARNING)
            for result in recent_results
        ):
            return StatusChoices.RECOVERING

        # Otherwise, it's a Warning status
        return StatusChoices.WARNING


class CheckNotificationState(models.Model):
    """Internal alert cadence state, kept separate from editable check data."""

    health_check: models.OneToOneField = models.OneToOneField(
        HealthCheck,
        db_column="check_id",
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="notification_state",
    )
    failure_count: models.PositiveIntegerField = models.PositiveIntegerField(default=0)
    last_attempt_count: models.PositiveIntegerField = models.PositiveIntegerField(
        default=0
    )
    last_immediate_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0
    )
    last_notified_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0,
        help_text=(
            "Unix timestamp of the last external notification for the current "
            "incident; 0 means the incident has never alerted"
        ),
    )
    first_failure_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0,
        help_text="Unix timestamp of the first failing sample in the current incident",
    )
    held_since: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0,
        help_text=(
            "Unix timestamp of the first sample held back because a site "
            "dependency of this check is down; 0 when the check is not held"
        ),
    )
    attempt_seq: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0,
        help_text=(
            "Monotonic counter of external notification attempts; never reset, "
            "it fences the acknowledgement written after a send"
        ),
    )
    attempt_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0,
        help_text=(
            "Unix timestamp of the current unacknowledged notification attempt; "
            "0 when no delivery is pending"
        ),
    )

    class Meta:
        db_table = "check_notification_state"


class CollectorIncident(models.Model):
    """A deduplicated collector/batch-level incident.

    One row per incident key. Persisting it is what makes a wedged batch or a
    stale-lease sweep a single bounded incident with timed reminders, instead of
    one notification per affected check on every collector iteration - and what
    makes that deduplication survive a service restart.
    """

    incident_key: models.CharField = models.CharField(max_length=200, primary_key=True)
    opened_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0
    )
    last_alert_at: models.PositiveBigIntegerField = models.PositiveBigIntegerField(
        default=0
    )
    alert_count: models.PositiveIntegerField = models.PositiveIntegerField(default=0)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "collector_incident"

    def __str__(self) -> str:
        return f"{self.incident_key} (opened {self.opened_at})"


class Result(models.Model):
    health_check: models.ForeignKey = models.ForeignKey(
        HealthCheck, on_delete=models.CASCADE, related_name="results"
    )
    status: models.CharField = models.CharField(
        "Status",
        max_length=10,
        choices=[
            (ResultStatus.OK, "OK"),
            (ResultStatus.WARNING, "Warning"),
            (ResultStatus.ERROR, "Error"),
        ],
    )
    created_at: models.DateTimeField = models.DateTimeField(
        "Created At", auto_now_add=True
    )
    data = models.JSONField("Metadata", blank=True, default=dict)

    class Meta:
        db_table = "check_result"
        indexes = [
            models.Index(
                fields=["health_check", "created_at"], name="result_check_created_idx"
            )
        ]

    def __str__(self):
        return f"Result {self.id} for {self.health_check} ({self.status})"


class LoginThrottleBucket(models.Model):
    """A fixed-window count of completed failures and owned password checks."""

    key: models.CharField = models.CharField(max_length=100, primary_key=True)
    expires_at: models.FloatField = models.FloatField(db_index=True)
    failures: models.PositiveIntegerField = models.PositiveIntegerField(default=0)
    pending: models.PositiveIntegerField = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "login_throttle_bucket"
