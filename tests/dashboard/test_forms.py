"""Tests for Django forms."""

import json
import pytest

from nyxboard.forms import (
    HttpHealthCheckForm,
    DnsHealthCheckForm,
    SmtpHealthCheckForm,
    ImapHealthCheckForm,
    TcpHealthCheckForm,
    PingHealthCheckForm,
    JsonMetricsHealthCheckForm,
    GenericHealthCheckForm,
    METRIC_WORK_ERROR,
)
from nyxboard.models import Service, HealthCheck
from nyxmon.domain import CheckType


@pytest.fixture
def service(db):
    """Create a test service."""
    return Service.objects.create(name="Test Service")


class TestHttpHealthCheckForm:
    """Tests for HttpHealthCheckForm."""

    def test_check_type_auto_set_to_http(self, service):
        """Test that check_type is automatically set to HTTP."""
        form = HttpHealthCheckForm(
            data={
                "name": "Test HTTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,  # Hidden field, but needs to be in POST data
                "url": "https://example.com",
                "check_interval": 300,
                "disabled": False,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.HTTP

    def test_check_type_hidden_in_form(self, service):
        """Test that check_type field is hidden."""
        form = HttpHealthCheckForm()
        assert form.fields["check_type"].widget.__class__.__name__ == "HiddenInput"

    def test_url_field_label(self, service):
        """Test that url field label is 'URL'."""
        form = HttpHealthCheckForm()
        assert form.fields["url"].label == "URL"

    def test_url_validator_appended(self, service):
        """Test that URLValidator is appended to url field validators."""
        form = HttpHealthCheckForm()
        validator_classes = [
            v.__class__.__name__ for v in form.fields["url"].validators
        ]
        assert "URLValidator" in validator_classes

    def test_valid_url_passes(self, service):
        """Test that valid URLs pass validation."""
        form = HttpHealthCheckForm(
            data={
                "name": "Test HTTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,
                "url": "https://example.com/api/health",
                "check_interval": 300,
                "disabled": False,
            }
        )
        assert form.is_valid(), form.errors

    def test_invalid_url_fails(self, service):
        """Test that invalid URLs fail validation."""
        form = HttpHealthCheckForm(
            data={
                "name": "Test HTTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,
                "url": "not-a-valid-url",
                "check_interval": 300,
                "disabled": False,
            }
        )
        assert not form.is_valid()
        assert "url" in form.errors

    def test_data_field_set_to_empty_dict(self, service):
        """Test that data field is set to empty dict."""
        form = HttpHealthCheckForm(
            data={
                "name": "Test HTTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,
                "url": "https://example.com",
                "check_interval": 300,
                "disabled": False,
            }
        )
        assert form.is_valid()
        instance = form.save()
        assert instance.data == {}

    def test_check_type_tampering_prevention(self, service):
        """Test that check_type is explicitly set in save() to prevent tampering."""
        # Try to set check_type to DNS in POST data
        form = HttpHealthCheckForm(
            data={
                "name": "Test HTTP Check",
                "service": service.id,
                "check_type": CheckType.DNS,  # Attempt tampering
                "url": "https://example.com",
                "check_interval": 300,
                "disabled": False,
            }
        )
        assert form.is_valid()
        instance = form.save()
        # Should still be HTTP, not DNS
        assert instance.check_type == CheckType.HTTP

    def test_json_http_check_type_preserved_on_create(self, service):
        """Test that JSON-HTTP check type is preserved when creating via initial data."""
        form = HttpHealthCheckForm(
            data={
                "name": "Test JSON-HTTP Check",
                "service": service.id,
                "check_type": CheckType.JSON_HTTP,
                "url": "https://api.example.com/health",
                "check_interval": 300,
                "disabled": False,
            },
            initial={"check_type": CheckType.JSON_HTTP},
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.JSON_HTTP

    def test_json_http_check_type_preserved_on_edit(self, service):
        """Test that JSON-HTTP check type is preserved when editing."""
        # Create a JSON-HTTP check
        health_check = HealthCheck.objects.create(
            name="Existing JSON-HTTP Check",
            service=service,
            check_type=CheckType.JSON_HTTP,
            url="https://api.example.com/health",
            check_interval=300,
        )

        # Edit it via form
        form = HttpHealthCheckForm(
            data={
                "name": "Updated JSON-HTTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,  # Try to tamper
                "url": "https://api.example.com/health/v2",
                "check_interval": 300,
                "disabled": False,
            },
            instance=health_check,
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        # Should still be JSON-HTTP, not HTTP
        assert instance.check_type == CheckType.JSON_HTTP


class TestDnsHealthCheckForm:
    """Tests for DnsHealthCheckForm."""

    def test_expected_ips_parsing_single_ip(self, service):
        """Test expected_ips parsing with single IP."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        expected_ips = form.cleaned_data["expected_ips"]
        assert expected_ips == ["192.168.1.100"]

    def test_expected_ips_parsing_multiple_ips(self, service):
        """Test expected_ips parsing with multiple IPs (one per line)."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100\n192.168.1.101\n192.168.1.102",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        expected_ips = form.cleaned_data["expected_ips"]
        assert expected_ips == ["192.168.1.100", "192.168.1.101", "192.168.1.102"]

    def test_expected_ips_invalid_ip(self, service):
        """Test that invalid IP addresses fail validation."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100\ninvalid-ip\n192.168.1.102",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert not form.is_valid()
        assert "expected_ips" in form.errors
        assert "invalid-ip" in str(form.errors["expected_ips"])

    def test_expected_ips_required(self, service):
        """Test that expected_ips is required for DNS checks."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "",  # Empty
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert not form.is_valid()
        assert "expected_ips" in form.errors

    def test_timeout_field_defaults_and_constraints(self, service):
        """Test timeout field has proper default and constraints."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["timeout"] == 5.0

        # Test min value constraint
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 0.05,  # Below min
            }
        )
        assert not form.is_valid()
        assert "timeout" in form.errors

    def test_query_type_validation_a_and_aaaa(self, service):
        """Test that only A and AAAA query types are accepted."""
        # A record should work
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors

        # AAAA record should work
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "2001:db8::1",
                "query_type": "AAAA",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors

    def test_data_jsonfield_serialization(self, service):
        """Test that data JSONField is properly serialized in save()."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100\n192.168.1.101",
                "dns_server": "8.8.8.8",
                "source_ip": "192.168.1.50",
                "query_type": "A",
                "timeout": 10.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()

        assert instance.data == {
            "expected_ips": ["192.168.1.100", "192.168.1.101"],
            "query_type": "A",
            "timeout": 10.0,
            "dns_server": "8.8.8.8",
            "source_ip": "192.168.1.50",
        }

    def test_editing_existing_dns_check_populates_fields(self, service):
        """Test that editing an existing DNS check populates fields from data."""
        # Create a DNS check with data
        health_check = HealthCheck.objects.create(
            name="Existing DNS Check",
            service=service,
            check_type=CheckType.DNS,
            url="example.com",
            check_interval=300,
            data={
                "expected_ips": ["192.168.1.100", "192.168.1.101"],
                "dns_server": "8.8.8.8",
                "source_ip": "192.168.1.50",
                "query_type": "A",
                "timeout": 10.0,
            },
        )

        # Create form with instance
        form = DnsHealthCheckForm(instance=health_check)

        # Check that fields are populated
        assert form.fields["expected_ips"].initial == "192.168.1.100\n192.168.1.101"
        assert form.fields["dns_server"].initial == "8.8.8.8"
        assert form.fields["source_ip"].initial == "192.168.1.50"
        assert form.fields["query_type"].initial == "A"
        assert form.fields["timeout"].initial == 10.0

    def test_check_type_auto_set_to_dns(self, service):
        """Test that check_type is automatically set to DNS."""
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.DNS,
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.DNS

    def test_url_field_label_is_domain(self, service):
        """Test that url field label is 'Domain' not 'URL'."""
        form = DnsHealthCheckForm()
        assert form.fields["url"].label == "Domain"

    def test_check_type_tampering_prevention(self, service):
        """Test that check_type is explicitly set in save() to prevent tampering."""
        # Try to set check_type to HTTP in POST data
        form = DnsHealthCheckForm(
            data={
                "name": "Test DNS Check",
                "service": service.id,
                "check_type": CheckType.HTTP,  # Attempt tampering
                "url": "example.com",
                "check_interval": 300,
                "disabled": False,
                "expected_ips": "192.168.1.100",
                "query_type": "A",
                "timeout": 5.0,
            }
        )
        assert form.is_valid()
        instance = form.save()
        # Should still be DNS, not HTTP
        assert instance.check_type == CheckType.DNS

    def _dns_form_data(self, service, **overrides):
        data = {
            "name": "Mail DNS",
            "service": service.id,
            "check_type": CheckType.DNS,
            "url": "example.com",
            "check_interval": 300,
            "disabled": False,
            "expected_ips": "192.0.2.10",
            "query_type": "A",
            "timeout": 5.0,
        }
        data.update(overrides)
        return data

    def test_fallback_dns_servers_are_stored_as_ordered_dns_servers(self, service):
        form = DnsHealthCheckForm(
            data=self._dns_form_data(
                service,
                dns_server="192.0.2.53",
                fallback_dns_servers="198.51.100.53\n\n 2001:db8::53 ",
            )
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data == {
            "expected_ips": ["192.0.2.10"],
            "query_type": "A",
            "timeout": 5.0,
            "dns_servers": ["192.0.2.53", "198.51.100.53", "2001:db8::53"],
        }

    def test_fallback_dns_servers_need_a_primary_server(self, service):
        form = DnsHealthCheckForm(
            data=self._dns_form_data(service, fallback_dns_servers="198.51.100.53")
        )
        assert not form.is_valid()
        assert "fallback_dns_servers" in form.errors

    def test_fallback_dns_servers_reject_invalid_and_too_many(self, service):
        invalid = DnsHealthCheckForm(
            data=self._dns_form_data(
                service, dns_server="192.0.2.53", fallback_dns_servers="ns2.example"
            )
        )
        assert not invalid.is_valid()
        assert "fallback_dns_servers" in invalid.errors

        too_many = DnsHealthCheckForm(
            data=self._dns_form_data(
                service,
                dns_server="192.0.2.53",
                fallback_dns_servers="192.0.2.1\n192.0.2.2\n192.0.2.3\n192.0.2.4",
            )
        )
        assert not too_many.is_valid()
        assert "fallback_dns_servers" in too_many.errors

    def test_editing_a_dns_servers_check_keeps_its_servers(self, service):
        health_check = HealthCheck.objects.create(
            name="Mail DNS",
            service=service,
            check_type=CheckType.DNS,
            url="example.com",
            check_interval=300,
            data={
                "expected_ips": ["192.0.2.10"],
                "dns_servers": ["192.0.2.53", "198.51.100.53"],
                "query_type": "A",
                "timeout": 5.0,
            },
        )
        form = DnsHealthCheckForm(instance=health_check)
        assert form.fields["dns_server"].initial == "192.0.2.53"
        assert form.fields["fallback_dns_servers"].initial == "198.51.100.53"

        bound = DnsHealthCheckForm(
            instance=health_check,
            data=self._dns_form_data(
                service,
                dns_server="192.0.2.53",
                fallback_dns_servers="198.51.100.53",
            ),
        )
        assert bound.is_valid(), bound.errors
        assert bound.save().data["dns_servers"] == ["192.0.2.53", "198.51.100.53"]

    def test_a_scoped_ipv6_server_keeps_its_zone(self, service):
        health_check = HealthCheck.objects.create(
            name="LAN DNS",
            service=service,
            check_type=CheckType.DNS,
            url="example.com",
            check_interval=300,
            data={
                "expected_ips": ["192.0.2.10"],
                "dns_servers": ["fe80::1%en0", "192.0.2.53"],
            },
        )
        form = DnsHealthCheckForm(
            instance=health_check,
            data=self._dns_form_data(
                service,
                name="Renamed",
                dns_server="fe80::1%en0",
                fallback_dns_servers="192.0.2.53",
            ),
        )
        assert form.is_valid(), form.errors
        assert form.save().data["dns_servers"] == ["fe80::1%en0", "192.0.2.53"]

        single = DnsHealthCheckForm(
            data=self._dns_form_data(service, dns_server="fe80::1%en0")
        )
        assert single.is_valid(), single.errors
        assert single.save().data["dns_server"] == "fe80::1%en0"

        long_form = DnsHealthCheckForm(
            data=self._dns_form_data(
                service, dns_server="fe80:0000:0000:0000:0000:0000:0000:0001%en0"
            )
        )
        assert long_form.is_valid(), long_form.errors
        assert long_form.save().data["dns_server"] == "fe80::1%en0"

    @pytest.mark.parametrize("field", ["dns_server", "fallback_dns_servers"])
    @pytest.mark.parametrize(
        "server", ["fe80::1%en0\x00", "fe80::1%en 0", "fe80::1%ü", "ns1.example"]
    )
    def test_dns_server_addresses_reject_invalid_text(self, service, field, server):
        overrides = {field: server}
        if field == "fallback_dns_servers":
            overrides["dns_server"] = "192.0.2.53"
        form = DnsHealthCheckForm(data=self._dns_form_data(service, **overrides))
        assert not form.is_valid()
        assert field in form.errors

    def test_a_single_server_dns_servers_check_keeps_the_list_form(self, service):
        health_check = HealthCheck.objects.create(
            name="Mail DNS",
            service=service,
            check_type=CheckType.DNS,
            url="example.com",
            check_interval=300,
            data={"expected_ips": ["192.0.2.10"], "dns_servers": ["192.0.2.53"]},
        )
        form = DnsHealthCheckForm(
            instance=health_check,
            data=self._dns_form_data(service, name="Renamed", dns_server="192.0.2.53"),
        )
        assert form.is_valid(), form.errors
        data = form.save().data
        assert data["dns_servers"] == ["192.0.2.53"]
        assert "dns_server" not in data


class TestSmtpHealthCheckForm:
    """Tests for SmtpHealthCheckForm."""

    def test_check_type_auto_set_to_smtp(self, service):
        """Test that check_type is automatically set to SMTP."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "smtp://mail.example.com:587",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 587,
                "tls_mode": "starttls",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.SMTP

    def test_check_type_hidden_in_form(self, service):
        """Test that check_type field is hidden."""
        form = SmtpHealthCheckForm()
        assert form.fields["check_type"].widget.__class__.__name__ == "HiddenInput"

    def test_url_auto_generated_from_host_port(self, service):
        """Test that url is auto-generated from host and port."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "ignored",  # Will be overwritten
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 465,
                "tls_mode": "implicit",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.url == "mail.example.com"

    def test_data_jsonfield_serialization(self, service):
        """Test that data JSONField is properly serialized in save()."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "smtp://mail.example.com:587",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 587,
                "tls_mode": "starttls",
                "username": "user@example.com",
                "password": "secret123",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon-test]",
                "timeout": 45.0,
                "retries": 3,
                "retry_delay": 10.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()

        assert instance.data["host"] == "mail.example.com"
        assert instance.data["port"] == 587
        assert instance.data["tls"] == "starttls"
        assert instance.data["username"] == "user@example.com"
        assert instance.data["password"] == "secret123"
        assert instance.data["from_addr"] == "monitor@example.com"
        assert instance.data["to_addr"] == "test@example.com"
        assert instance.data["subject_prefix"] == "[nyxmon-test]"
        assert instance.data["timeout"] == 45.0
        assert instance.data["retries"] == 3
        assert instance.data["retry_delay"] == 10.0

    def test_password_required_when_username_provided(self, service):
        """Test that password is required when username is provided."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "smtp://mail.example.com:587",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 587,
                "tls_mode": "starttls",
                "username": "user@example.com",
                "password": "",  # Empty password with username
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            }
        )
        assert not form.is_valid()
        assert "password" in form.errors

    def test_password_not_required_without_username(self, service):
        """Test that password is not required when username is empty."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "smtp://mail.example.com:25",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 25,
                "tls_mode": "none",
                "username": "",  # No username
                "password": "",  # No password - should be fine
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            }
        )
        assert form.is_valid(), form.errors

    def test_editing_existing_smtp_check_populates_fields(self, service):
        """Test that editing an existing SMTP check populates fields from data."""
        health_check = HealthCheck.objects.create(
            name="Existing SMTP Check",
            service=service,
            check_type=CheckType.SMTP,
            url="smtp://mail.example.com:587",
            check_interval=300,
            data={
                "host": "mail.example.com",
                "port": 587,
                "tls": "starttls",
                "username": "user@example.com",
                "password": "secret123",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            },
        )

        form = SmtpHealthCheckForm(instance=health_check)

        assert form.fields["host"].initial == "mail.example.com"
        assert form.fields["port"].initial == 587
        assert form.fields["tls_mode"].initial == "starttls"
        assert form.fields["username"].initial == "user@example.com"
        # Password should NOT be populated for security
        assert form.fields["from_addr"].initial == "monitor@example.com"
        assert form.fields["to_addr"].initial == "test@example.com"

    def test_password_preserved_when_editing_without_new_password(self, service):
        """Test that existing password is preserved when editing without providing new one."""
        health_check = HealthCheck.objects.create(
            name="Existing SMTP Check",
            service=service,
            check_type=CheckType.SMTP,
            url="smtp://mail.example.com:587",
            check_interval=300,
            data={
                "host": "mail.example.com",
                "port": 587,
                "tls": "starttls",
                "username": "user@example.com",
                "password": "original_secret",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            },
        )

        form = SmtpHealthCheckForm(
            data={
                "name": "Updated SMTP Check",
                "service": service.id,
                "check_type": CheckType.SMTP,
                "url": "smtp://mail.example.com:587",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 587,
                "tls_mode": "starttls",
                "username": "user@example.com",
                "password": "",  # Empty - should keep existing
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            },
            instance=health_check,
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data["password"] == "original_secret"

    def test_check_type_tampering_prevention(self, service):
        """Test that check_type is explicitly set in save() to prevent tampering."""
        form = SmtpHealthCheckForm(
            data={
                "name": "Test SMTP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,  # Attempt tampering
                "url": "smtp://mail.example.com:587",
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 587,
                "tls_mode": "starttls",
                "from_addr": "monitor@example.com",
                "to_addr": "test@example.com",
                "subject_prefix": "[nyxmon]",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 5.0,
            }
        )
        assert form.is_valid()
        instance = form.save()
        assert instance.check_type == CheckType.SMTP


class TestImapHealthCheckForm:
    """Tests for ImapHealthCheckForm."""

    def test_check_type_auto_set_to_imap(self, service):
        """Test that check_type is automatically set to IMAP."""
        form = ImapHealthCheckForm(
            data={
                "name": "Test IMAP Check",
                "service": service.id,
                "check_type": CheckType.IMAP,
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "secret123",
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.IMAP

    def test_hidden_fields_configuration(self, service):
        """Test that check_type and url fields are hidden and url is optional."""
        form = ImapHealthCheckForm()
        assert form.fields["check_type"].widget.__class__.__name__ == "HiddenInput"
        assert form.fields["url"].widget.__class__.__name__ == "HiddenInput"
        assert form.fields["url"].required is False

    def test_url_auto_generated_from_host_port(self, service):
        """Test that url is auto-generated from host and port."""
        form = ImapHealthCheckForm(
            data={
                "name": "Test IMAP Check",
                "service": service.id,
                "check_type": CheckType.IMAP,
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 143,
                "tls_mode": "starttls",
                "username": "user@example.com",
                "password": "secret123",
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.url == "mail.example.com"

    def test_data_jsonfield_serialization(self, service):
        """Test that data JSONField is properly serialized in save()."""
        form = ImapHealthCheckForm(
            data={
                "name": "Test IMAP Check",
                "service": service.id,
                "check_type": CheckType.IMAP,
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "secret123",
                "folder": "Monitoring",
                "search_subject": "[nyxmon-test]",
                "max_age_minutes": 60,
                "delete_after_check": False,
                "no_recent_message_severity": "warning",
                "timeout": 45.0,
                "retries": 3,
                "retry_delay": 15.0,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()

        assert instance.data["host"] == "mail.example.com"
        assert instance.data["port"] == 993
        assert instance.data["tls_mode"] == "implicit"
        assert instance.data["username"] == "user@example.com"
        assert instance.data["password"] == "secret123"
        assert instance.data["folder"] == "Monitoring"
        assert instance.data["search_subject"] == "[nyxmon-test]"
        assert instance.data["max_age_minutes"] == 60
        assert instance.data["delete_after_check"] is False
        assert instance.data["no_recent_message_severity"] == "warning"
        assert instance.data["timeout"] == 45.0
        assert instance.data["retries"] == 3
        assert instance.data["retry_delay"] == 15.0

    def test_password_required_for_imap(self, service):
        """Test that password is required for IMAP checks."""
        form = ImapHealthCheckForm(
            data={
                "name": "Test IMAP Check",
                "service": service.id,
                "check_type": CheckType.IMAP,
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "",  # Empty password
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            }
        )
        assert not form.is_valid()
        assert "password" in form.errors

    def test_editing_existing_imap_check_populates_fields(self, service):
        """Test that editing an existing IMAP check populates fields from data."""
        health_check = HealthCheck.objects.create(
            name="Existing IMAP Check",
            service=service,
            check_type=CheckType.IMAP,
            url="imap://mail.example.com:993",
            check_interval=300,
            data={
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "secret123",
                "folder": "Monitoring",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 45,
                "delete_after_check": False,
                "no_recent_message_severity": "warning",
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            },
        )

        form = ImapHealthCheckForm(instance=health_check)

        assert form.fields["host"].initial == "mail.example.com"
        assert form.fields["port"].initial == 993
        assert form.fields["tls_mode"].initial == "implicit"
        assert form.fields["username"].initial == "user@example.com"
        assert form.fields["folder"].initial == "Monitoring"
        assert form.fields["search_subject"].initial == "[nyxmon]"
        assert form.fields["max_age_minutes"].initial == 45
        assert form.fields["delete_after_check"].initial is False
        assert form.fields["no_recent_message_severity"].initial == "warning"

    def test_password_preserved_when_editing_without_new_password(self, service):
        """Test that existing password is preserved when editing without providing new one."""
        health_check = HealthCheck.objects.create(
            name="Existing IMAP Check",
            service=service,
            check_type=CheckType.IMAP,
            url="imap://mail.example.com:993",
            check_interval=300,
            data={
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "original_secret",
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            },
        )

        form = ImapHealthCheckForm(
            data={
                "name": "Updated IMAP Check",
                "service": service.id,
                "check_type": CheckType.IMAP,
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "",  # Empty - should keep existing
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            },
            instance=health_check,
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data["password"] == "original_secret"

    def test_check_type_tampering_prevention(self, service):
        """Test that check_type is explicitly set in save() to prevent tampering."""
        form = ImapHealthCheckForm(
            data={
                "name": "Test IMAP Check",
                "service": service.id,
                "check_type": CheckType.HTTP,  # Attempt tampering
                "check_interval": 300,
                "disabled": False,
                "host": "mail.example.com",
                "port": 993,
                "tls_mode": "implicit",
                "username": "user@example.com",
                "password": "secret123",
                "folder": "INBOX",
                "search_subject": "[nyxmon]",
                "max_age_minutes": 30,
                "delete_after_check": True,
                "timeout": 30.0,
                "retries": 2,
                "retry_delay": 10.0,
            }
        )
        assert form.is_valid()
        instance = form.save()
        assert instance.check_type == CheckType.IMAP


class TestGenericHealthCheckForm:
    """Tests for GenericHealthCheckForm used for unmapped check types (TCP, Ping, etc.)."""

    def test_unmapped_check_type_preserved_on_edit(self, service):
        """Test that unmapped check types (TCP, Ping, etc.) are preserved when editing."""
        # Create a TCP check (unmapped type)
        health_check = HealthCheck.objects.create(
            name="Existing TCP Check",
            service=service,
            check_type=CheckType.TCP,
            url="tcp://example.com:3306",
            check_interval=300,
        )

        # Edit it via generic form (fallback for unmapped types)
        form = GenericHealthCheckForm(
            data={
                "name": "Updated TCP Check",
                "service": service.id,
                "check_type": CheckType.TCP,
                "url": "tcp://example.com:3307",
                "check_interval": 300,
                "disabled": False,
            },
            instance=health_check,
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        # Should still be TCP
        assert instance.check_type == CheckType.TCP
        assert instance.url == "tcp://example.com:3307"

    def test_unmapped_check_type_created_with_initial_data(self, service):
        """Test that unmapped check types can be created via initial data."""
        form = GenericHealthCheckForm(
            data={
                "name": "New Ping Check",
                "service": service.id,
                "check_type": CheckType.PING,
                "url": "8.8.8.8",
                "check_interval": 300,
                "disabled": False,
            },
            initial={"check_type": CheckType.PING},
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.PING
        assert instance.url == "8.8.8.8"

    def test_data_field_preserved_on_edit(self, service):
        """Test that existing data field is preserved when editing unmapped types."""
        # Create a TCP check with custom data (e.g., timeout config)
        tcp_config = {"timeout": 10, "port": 3306}
        health_check = HealthCheck.objects.create(
            name="TCP Check with Config",
            service=service,
            check_type=CheckType.TCP,
            url="tcp://example.com:3306",
            check_interval=300,
            data=tcp_config,
        )

        # Edit basic fields via generic form
        form = GenericHealthCheckForm(
            data={
                "name": "Updated TCP Check",
                "service": service.id,
                "check_type": CheckType.TCP,
                "url": "tcp://example.com:3307",
                "check_interval": 300,  # Keep same valid interval
                "disabled": False,
            },
            instance=health_check,
        )
        assert form.is_valid(), form.errors
        instance = form.save()

        # Data field should be preserved (not wiped)
        assert instance.data == tcp_config
        # But basic fields should be updated
        assert instance.name == "Updated TCP Check"
        assert instance.url == "tcp://example.com:3307"

    def test_data_field_empty_on_create(self, service):
        """Test that new checks get empty data dict by default."""
        form = GenericHealthCheckForm(
            data={
                "name": "New Ping Check",
                "service": service.id,
                "check_type": CheckType.PING,
                "url": "192.168.1.1",
                "check_interval": 300,
                "disabled": False,
            },
            initial={"check_type": CheckType.PING},
        )
        assert form.is_valid(), form.errors
        instance = form.save()

        # New checks should have empty data dict (model default)
        assert instance.data == {}


class TestGenericHealthCheckFormLegacyTypes:
    """Tests for GenericHealthCheckForm handling of legacy/deprecated check types."""

    def test_legacy_check_type_preserved_when_browser_omits_field(self, service):
        """Regression test: editing legacy instance where browser omits check_type from POST.

        When a field has `disabled=True` at the Django level, browsers don't submit
        it in POST data. This test verifies the form correctly preserves the legacy
        check_type value from the instance in this scenario.
        """
        # Create a legacy 'custom' check in the database
        # Note: In real usage, this would be a pre-existing check from before
        # the CustomExecutor was removed. We simulate by directly setting check_type.
        legacy_check = HealthCheck.objects.create(
            name="Legacy Custom Check",
            service=service,
            check_type="custom",  # Legacy type not in SUPPORTED_CHECK_TYPES
            url="legacy://example.com",
            check_interval=300,
            data={"host": "example.com", "command": "test"},
        )

        # Simulate browser POST where disabled field is omitted
        # (no check_type in POST data, as browsers don't submit disabled fields)
        form = GenericHealthCheckForm(
            data={
                "name": "Updated Legacy Check",
                "service": service.id,
                # check_type intentionally omitted - browser won't send disabled field
                "url": "legacy://example.com",
                "check_interval": 300,
                "disabled": True,  # Operator disables the legacy check
            },
            instance=legacy_check,
        )

        assert form.is_valid(), form.errors
        instance = form.save()

        # Critical: check_type must be preserved as 'custom', not changed/lost
        assert instance.check_type == "custom"
        assert instance.name == "Updated Legacy Check"
        assert instance.disabled is True

    def test_legacy_check_type_field_is_disabled(self, service):
        """Test that check_type field is disabled for legacy checks."""
        legacy_check = HealthCheck.objects.create(
            name="Legacy Custom Check",
            service=service,
            check_type="custom",
            url="legacy://example.com",
            check_interval=300,
        )

        form = GenericHealthCheckForm(instance=legacy_check)

        # Field should be disabled at Django level
        assert form.fields["check_type"].disabled is True
        # Legacy type should be in choices
        choices = dict(form.fields["check_type"].choices)
        assert "custom" in choices
        assert "DEPRECATED" in choices["custom"]

    def test_legacy_check_type_not_added_on_create(self, service):
        """Test that legacy types cannot be used to create new checks.

        This prevents ?type=custom URL parameter from creating new legacy checks.
        """
        # Try to create a new check with a legacy type via initial data
        form = GenericHealthCheckForm(
            data={
                "name": "New Check",
                "service": service.id,
                "check_type": "custom",  # Attempt to use legacy type
                "url": "http://example.com",
                "check_interval": 300,
                "disabled": False,
            },
            initial={"check_type": "custom"},  # Simulate ?type=custom
        )

        # Form should not add 'custom' to choices for new instances
        choices = dict(form.fields["check_type"].choices)
        assert "custom" not in choices

        # Form should be invalid because 'custom' is not a valid choice
        assert not form.is_valid()
        assert "check_type" in form.errors

    def test_legacy_check_shows_deprecation_warning(self, service):
        """Test that editing legacy checks shows deprecation warning."""
        legacy_check = HealthCheck.objects.create(
            name="Legacy Custom Check",
            service=service,
            check_type="custom",
            url="legacy://example.com",
            check_interval=300,
        )

        form = GenericHealthCheckForm(instance=legacy_check)

        assert len(form.warnings) == 1
        assert "deprecated" in form.warnings[0].lower()
        assert "custom" in form.warnings[0]

    def test_no_warning_for_supported_check_types(self, service):
        """Test that supported check types don't show deprecation warning."""
        tcp_check = HealthCheck.objects.create(
            name="TCP Check",
            service=service,
            check_type=CheckType.TCP,
            url="example.com",
            check_interval=300,
        )

        form = GenericHealthCheckForm(instance=tcp_check)

        assert len(form.warnings) == 0
        assert form.fields["check_type"].disabled is False


class TestTcpHealthCheckForm:
    """Tests for TcpHealthCheckForm warnings and serialization."""

    @staticmethod
    def _data(service, **overrides):
        data = {
            "name": "SMTP STARTTLS probe",
            "service": service.id,
            "check_type": CheckType.TCP,
            "check_interval": 300,
            "disabled": False,
            "host": "mail.example.com",
            "port": 587,
            "tls_mode": "starttls",
            "connect_timeout": 10.0,
            "tls_handshake_timeout": 10.0,
            "retries": 1,
            "retry_delay": 0.0,
            "check_cert_expiry": True,
            "min_cert_days": 14,
            "sni": "",
            "verify": True,
        }
        data.update(overrides)
        return data

    def test_generic_starttls_is_valid_but_warns(self, service):
        form = TcpHealthCheckForm(data=self._data(service, starttls_protocol="generic"))
        assert form.is_valid(), form.errors
        assert any("Generic STARTTLS sends STARTTLS" in w for w in form.warnings)
        assert any("Port 587 normally speaks SMTP" in w for w in form.warnings)
        instance = form.save()
        assert instance.data["starttls_protocol"] == "generic"
        assert instance.data["starttls_command"] == "STARTTLS\r\n"

    @pytest.mark.parametrize(
        ("port", "expected"),
        [
            (25, "smtp"),
            (587, "smtp"),
            (143, "imap"),
            (4190, "sieve"),
            (2525, "generic"),
        ],
    )
    @pytest.mark.parametrize("submitted", ["auto", ""])
    def test_starttls_protocol_inferred_from_port(
        self, service, port, expected, submitted
    ):
        form = TcpHealthCheckForm(
            data=self._data(service, port=port, starttls_protocol=submitted)
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data["starttls_protocol"] == expected
        if expected == "generic":
            assert any("Generic STARTTLS" in w for w in form.warnings)
        else:
            assert form.warnings == []

    def test_explicit_starttls_protocol_overrides_port(self, service):
        form = TcpHealthCheckForm(
            data=self._data(service, port=2525, starttls_protocol="smtp")
        )
        assert form.is_valid(), form.errors
        assert form.save().data["starttls_protocol"] == "smtp"
        assert form.warnings == []

    def test_starttls_protocol_not_stored_without_starttls(self, service):
        form = TcpHealthCheckForm(
            data=self._data(
                service, port=465, tls_mode="implicit", starttls_protocol="smtp"
            )
        )
        assert form.is_valid(), form.errors
        assert "starttls_protocol" not in form.save().data

    def test_legacy_starttls_check_shows_generic(self, service):
        check = HealthCheck.objects.create(
            name="Legacy STARTTLS",
            service=service,
            check_type=CheckType.TCP,
            url="mail.example.com",
            data={"host": "mail.example.com", "port": 25, "tls_mode": "starttls"},
        )
        form = TcpHealthCheckForm(instance=check)
        assert form.fields["starttls_protocol"].initial == "generic"

    def test_edit_preserves_generic_only_options(self, service):
        check = HealthCheck.objects.create(
            name="Custom STARTTLS",
            service=service,
            check_type=CheckType.TCP,
            url="svc.example.com",
            data={
                "host": "svc.example.com",
                "port": 7000,
                "tls_mode": "starttls",
                "starttls_protocol": "generic",
                "starttls_command": "UPGRADE\r\n",
                "starttls_read_greeting": True,
            },
        )
        form = TcpHealthCheckForm(
            instance=check,
            data=self._data(
                service, name="Renamed", port=7000, starttls_protocol="generic"
            ),
        )
        assert form.is_valid(), form.errors
        data = form.save().data
        assert data["starttls_command"] == "UPGRADE\r\n"
        assert data["starttls_read_greeting"] is True

    def test_rejects_unknown_starttls_protocol(self, service):
        form = TcpHealthCheckForm(data=self._data(service, starttls_protocol="pop3"))
        assert not form.is_valid()
        assert "starttls_protocol" in form.errors

    def test_none_tls_disables_cert_expiry(self, service):
        form = TcpHealthCheckForm(
            data={
                "name": "Plain TCP",
                "service": service.id,
                "check_type": CheckType.TCP,
                "check_interval": 300,
                "disabled": False,
                "host": "example.com",
                "port": 25,
                "tls_mode": "none",
                "connect_timeout": 10.0,
                "tls_handshake_timeout": 10.0,
                "retries": 0,
                "retry_delay": 0.0,
                "check_cert_expiry": True,  # should be cleared
                "min_cert_days": 14,
                "sni": "",
                "verify": True,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data["check_cert_expiry"] is False


class TestPingHealthCheckForm:
    """Tests for PingHealthCheckForm validation and serialization."""

    @staticmethod
    def _data(service, **overrides):
        data = {
            "name": "Router ping",
            "service": service.id,
            "check_type": CheckType.PING,
            "check_interval": 60,
            "disabled": False,
            "host": " 192.168.1.1 ",
            "timeout": 2.0,
            "count": 4,
            "interval": 0.5,
        }
        data.update(overrides)
        return data

    def test_saves_host_as_url_and_config_as_data(self, service):
        form = PingHealthCheckForm(data=self._data(service))
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.PING
        assert instance.url == "192.168.1.1"
        assert instance.data == {"timeout": 2.0, "count": 4, "interval": 0.5}

    @pytest.mark.parametrize("host", ["-f", "nas local", "   "])
    def test_rejects_unsafe_or_empty_host(self, service, host):
        form = PingHealthCheckForm(data=self._data(service, host=host))
        assert not form.is_valid()
        assert "host" in form.errors

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("timeout", 0),
            ("timeout", 61),
            ("count", 0),
            ("count", 21),
            ("interval", -1),
        ],
    )
    def test_rejects_out_of_range_values(self, service, field, value):
        form = PingHealthCheckForm(data=self._data(service, **{field: value}))
        assert not form.is_valid()
        assert field in form.errors

    def test_edit_prefills_and_preserves_unrelated_data(self, service):
        health_check = HealthCheck.objects.create(
            name="NAS",
            service=service,
            check_type=CheckType.PING,
            url="nas.local",
            check_interval=300,
            data={"host": "old.local", "count": 5, "max_runtime_seconds": 90},
        )
        form = PingHealthCheckForm(instance=health_check)
        assert form.fields["host"].initial == "old.local"
        assert form.fields["count"].initial == 5
        assert form.fields["timeout"].initial == 5.0

        form = PingHealthCheckForm(
            data=self._data(service, host="nas.local"), instance=health_check
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.url == "nas.local"
        assert instance.data == {
            "count": 4,
            "max_runtime_seconds": 90,
            "timeout": 2.0,
            "interval": 0.5,
        }


def _nested(depth):
    value = 0
    for _ in range(depth):
        value = [value]
    return value


class TestJsonMetricsHealthCheckForm:
    """Tests for JsonMetricsHealthCheckForm parsing and serialization."""

    def test_requires_checks_json_to_be_valid_json(self, service):
        form = JsonMetricsHealthCheckForm(
            data={
                "name": "Mail metrics thresholds",
                "service": service.id,
                "check_type": CheckType.JSON_METRICS,
                "check_interval": 300,
                "disabled": False,
                "url": "http://localhost:9100/.well-known/health",
                "auth_username": "",
                "auth_password": "",
                "timeout": 10.0,
                "retries": 1,
                "retry_delay": 2.0,
                "checks_json": "{not json}",
            }
        )
        assert not form.is_valid()
        assert "checks_json" in form.errors

    @staticmethod
    def _metrics_form(service, checks):
        return JsonMetricsHealthCheckForm(
            data={
                "name": "Mail metrics thresholds",
                "service": service.id,
                "check_type": CheckType.JSON_METRICS,
                "check_interval": 300,
                "disabled": False,
                "url": "http://localhost:9100/.well-known/health",
                "auth_username": "",
                "auth_password": "",
                "timeout": 10.0,
                "retries": 1,
                "retry_delay": 2.0,
                "checks_json": json.dumps(checks),
            }
        )

    @pytest.mark.parametrize(
        ("accepted", "refused"),
        [
            # Rule count.
            (
                [{"path": "$.a", "op": "<", "value": 1, "severity": "warning"}] * 256,
                [{"path": "$.a", "op": "<", "value": 1, "severity": "warning"}] * 257,
            ),
            # Cumulative UTF-8 path bytes.
            (
                [{"path": "é" * 4096, "op": "<", "value": 1, "severity": "warning"}]
                * 2,
                [{"path": "é" * 4096, "op": "<", "value": 1, "severity": "warning"}] * 2
                + [{"path": "$", "op": "<", "value": 1, "severity": "warning"}],
            ),
            # Cumulative expected-value bytes.
            (
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": "x" * 32_768,
                        "severity": "warning",
                    }
                ]
                * 2,
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": "x" * 32_768,
                        "severity": "warning",
                    }
                ]
                * 2
                + [{"path": "$.b", "op": "==", "value": None, "severity": "warning"}],
            ),
            # Expected-value depth.
            (
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": _nested(64),
                        "severity": "warning",
                    }
                ],
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": _nested(65),
                        "severity": "warning",
                    }
                ],
            ),
            # Expected-value nodes.
            (
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": [0] * 8191,
                        "severity": "warning",
                    }
                ],
                [
                    {
                        "path": "$.a",
                        "op": "==",
                        "value": [0] * 8192,
                        "severity": "warning",
                    }
                ],
            ),
        ],
    )
    def test_refuses_metric_work_the_agent_would_reject(
        self, service, accepted, refused
    ):
        form = self._metrics_form(service, accepted)
        assert form.is_valid(), form.errors
        form = self._metrics_form(service, refused)
        assert not form.is_valid()
        assert form.errors["checks_json"] == [METRIC_WORK_ERROR]

    def test_serializes_checks_and_optional_auth(self, service):
        checks_json = """
[
  {"path": "$.mail.queue_total", "op": "<", "value": 100, "severity": "warning"}
]
""".strip()
        form = JsonMetricsHealthCheckForm(
            data={
                "name": "Mail metrics thresholds",
                "service": service.id,
                "check_type": CheckType.JSON_METRICS,
                "check_interval": 300,
                "disabled": False,
                "url": "http://localhost:9100/.well-known/health",
                "auth_username": "nyxmon",
                "auth_password": "secret",
                "timeout": 10.0,
                "retries": 1,
                "retry_delay": 2.0,
                "checks_json": checks_json,
            }
        )
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.check_type == CheckType.JSON_METRICS
        assert instance.url == "http://localhost:9100/.well-known/health"
        assert instance.data["checks"][0]["path"] == "$.mail.queue_total"
        assert instance.data["auth"]["username"] == "nyxmon"
        assert instance.data["auth"]["password"] == "secret"

    def test_edit_keeps_a_stored_max_body_bytes(self, service):
        check = HealthCheck.objects.create(
            name="Metrics",
            service=service,
            check_type=CheckType.JSON_METRICS,
            url="http://localhost:9100/.well-known/health",
            data={
                "url": "http://localhost:9100/.well-known/health",
                "checks": [
                    {"path": "$.ok", "op": "==", "value": True, "severity": "warning"}
                ],
                "max_body_bytes": 4096,
            },
        )
        form = JsonMetricsHealthCheckForm(
            instance=check,
            data={
                "name": "Metrics",
                "service": service.id,
                "check_type": CheckType.JSON_METRICS,
                "check_interval": 300,
                "disabled": False,
                "url": "http://localhost:9100/.well-known/health",
                "auth_username": "",
                "auth_password": "",
                "timeout": 10.0,
                "retries": 1,
                "retry_delay": 2.0,
                "checks_json": json.dumps(check.data["checks"]),
            },
        )
        assert form.is_valid(), form.errors
        assert form.save().data["max_body_bytes"] == 4096


class TestMailTlsVerifyField:
    """TLS verification option on the SMTP and IMAP forms."""

    def _smtp_data(self, service, **overrides):
        data = {
            "name": "SMTP TLS",
            "service": service.id,
            "check_type": CheckType.SMTP,
            "check_interval": 300,
            "host": "mail.example.com",
            "port": 465,
            "tls_mode": "implicit",
            "from_addr": "monitor@example.com",
            "to_addr": "test@example.com",
            "subject_prefix": "[nyxmon]",
            "timeout": 30.0,
            "retries": 2,
            "retry_delay": 5.0,
        }
        data.update(overrides)
        return data

    def _imap_data(self, service, **overrides):
        data = {
            "name": "IMAP TLS",
            "service": service.id,
            "check_type": CheckType.IMAP,
            "check_interval": 300,
            "host": "mail.example.com",
            "port": 993,
            "tls_mode": "implicit",
            "username": "user@example.com",
            "password": "secret123",
            "folder": "INBOX",
            "search_subject": "[nyxmon]",
            "max_age_minutes": 30,
            "delete_after_check": True,
            "timeout": 30.0,
            "retries": 2,
            "retry_delay": 10.0,
        }
        data.update(overrides)
        return data

    @pytest.mark.parametrize(
        "form_class,data_builder",
        [
            (SmtpHealthCheckForm, "_smtp_data"),
            (ImapHealthCheckForm, "_imap_data"),
        ],
    )
    def test_missing_verify_keeps_verification_on(
        self, service, form_class, data_builder
    ):
        form = form_class(data=getattr(self, data_builder)(service))
        assert form.is_valid(), form.errors
        assert form.save().data["verify"] is True

    @pytest.mark.parametrize(
        "form_class,data_builder",
        [
            (SmtpHealthCheckForm, "_smtp_data"),
            (ImapHealthCheckForm, "_imap_data"),
        ],
    )
    def test_verify_false_is_saved_and_shown_on_edit(
        self, service, form_class, data_builder
    ):
        form = form_class(data=getattr(self, data_builder)(service, verify="false"))
        assert form.is_valid(), form.errors
        instance = form.save()
        assert instance.data["verify"] is False

        edit_form = form_class(instance=instance)
        assert edit_form.fields["verify"].initial == "false"

        form = form_class(
            data=getattr(self, data_builder)(service, verify="true"),
            instance=instance,
        )
        assert form.is_valid(), form.errors
        assert form.save().data["verify"] is True

    def test_invalid_verify_value_is_rejected(self, service):
        form = SmtpHealthCheckForm(data=self._smtp_data(service, verify="maybe"))
        assert not form.is_valid()
        assert "verify" in form.errors

    def test_existing_check_without_verify_defaults_to_verify(self, service):
        health_check = HealthCheck.objects.create(
            service=service,
            name="Legacy IMAP",
            check_type=CheckType.IMAP,
            url="mail.example.com",
            data={"host": "mail.example.com", "password": "x"},
        )
        form = ImapHealthCheckForm(instance=health_check)
        assert form.fields["verify"].initial == "true"
