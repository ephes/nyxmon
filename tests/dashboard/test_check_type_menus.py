"""Every "add check" menu offers every check type the model accepts."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse

from nyxboard.models import HealthCheck
from nyxboard.templatetags.check_menus import CHECK_TYPE_ICONS

CHECK_TYPES = [value for value, _label in HealthCheck.CHECK_TYPE_CHOICES]
MENU_RE = re.compile(r'<div class="dropdown-menu">(.*?)</div>', re.S)
LINK_RE = re.compile(r'<a href="([^"]+)" data-check-type="([^"]+)">([^<]*)</a>')


def _menus(response):
    assert response.status_code == 200
    return [
        LINK_RE.findall(block) for block in MENU_RE.findall(response.content.decode())
    ]


def _assert_complete(menu, create_url):
    assert [check_type for _href, check_type, _text in menu] == CHECK_TYPES
    for href, check_type, text in menu:
        parts = urlsplit(href.replace("&amp;", "&"))
        assert parts.path == create_url
        assert parse_qs(parts.query) == {"type": [check_type]}
        assert text.strip()


def test_every_check_type_has_an_icon():
    assert set(CHECK_TYPE_ICONS) == set(CHECK_TYPES)


@pytest.mark.django_db
class TestCheckTypeMenus:
    def test_dashboard_service_menu(self, client, service_factory, healthcheck_factory):
        service = service_factory()
        healthcheck_factory(service)

        menus = _menus(client.get(reverse("nyxboard:dashboard")))

        assert len(menus) == 1
        _assert_complete(
            menus[0],
            reverse(
                "nyxboard:healthcheck_create_for_service",
                kwargs={"service_id": service.id},
            ),
        )

    def test_dashboard_menu_without_checks(self, client, service_factory):
        service_factory()

        menus = _menus(client.get(reverse("nyxboard:dashboard")))

        assert len(menus) == 1
        _assert_complete(menus[0], reverse("nyxboard:healthcheck_create"))

    @pytest.mark.parametrize("with_check", [True, False])
    def test_healthcheck_list_menus(
        self, client, service_factory, healthcheck_factory, with_check
    ):
        service = service_factory()
        if with_check:
            healthcheck_factory(service)

        menus = _menus(client.get(reverse("nyxboard:healthcheck_list")))

        # Header menu, plus the empty-state menu when there is no check.
        assert len(menus) == (1 if with_check else 2)
        for menu in menus:
            _assert_complete(menu, reverse("nyxboard:healthcheck_create"))

    @pytest.mark.parametrize("with_check", [True, False])
    def test_service_detail_menus(
        self, client, service_factory, healthcheck_factory, with_check
    ):
        service = service_factory()
        if with_check:
            healthcheck_factory(service)

        menus = _menus(
            client.get(
                reverse("nyxboard:service_detail", kwargs={"service_id": service.id})
            )
        )

        assert len(menus) == (1 if with_check else 2)
        for menu in menus:
            _assert_complete(
                menu,
                reverse(
                    "nyxboard:healthcheck_create_for_service",
                    kwargs={"service_id": service.id},
                ),
            )
