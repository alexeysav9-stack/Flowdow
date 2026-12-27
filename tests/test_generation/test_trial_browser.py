"""Optional end-to-end check of the selection and trial download."""

import os

import pytest
from django.urls import reverse
from docx import Document

from tests.test_generation.test_wizard_selection import create_mapping


@pytest.mark.skipif(not os.getenv("FLOWDOW_TEST_CHROMIUM"), reason="Set FLOWDOW_TEST_CHROMIUM")
@pytest.mark.django_db(transaction=True)
def test_trial_download(live_server, client, admin_user, settings):
    from playwright.sync_api import sync_playwright

    mapping = create_mapping(admin_user, row_count=10)
    client.force_login(admin_user)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ["FLOWDOW_TEST_CHROMIUM"], chromium_sandbox=True
        )
        page = browser.new_page(locale="ru-RU")
        page.set_default_timeout(5000)
        cookie = settings.SESSION_COOKIE_NAME
        page.context.add_cookies(
            [{"name": cookie, "value": client.cookies[cookie].value, "url": live_server.url}]
        )
        page.goto(live_server.url + reverse("generation:wizard") + f"?mapping_id={mapping.pk}")
        row = page.locator(".record-checkbox").nth(8)
        row.check()
        cards = page.locator("#wizardSampleCards")
        cards.get_by_text("Испытуемый 009", exact=False).wait_for()
        if settings.ONLYOFFICE_ENABLED:
            cards.locator("[data-trial-open]").click()
            page.locator("#trialViewer [role=status]").wait_for(state="hidden", timeout=30000)
            assert page.locator("#trialCanvas iframe").is_visible()
            page.locator("#trialViewer .btn-close").click()
        with page.expect_download() as download:
            cards.locator("[name=trial_id]").click()
        assert Document(download.value.path()).paragraphs[0].text == "Запись Испытуемый 009"
        row.uncheck()
        assert cards.inner_text() == ""
        assert page.locator("#wizardLaunch").is_disabled()
        browser.close()
