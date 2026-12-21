"""Opt-in test of the installed offline engine in a real Chromium browser."""

import os

import pytest
from django.urls import reverse
from docx import Document

from apps.templates_manager.models import Template
from tests.conftest import make_csv_bytes


@pytest.mark.skipif(
    not os.getenv("FLOWDOW_TEST_CHROMIUM"), reason="Requires Chromium and Playwright"
)
@pytest.mark.django_db(transaction=True)
def test_offline_docx_drag_click_and_save(live_server, client, standard_user, settings, tmp_path):
    from playwright.sync_api import sync_playwright

    settings.MEDIA_ROOT = tmp_path
    assert settings.ONLYOFFICE_ENABLED
    client.force_login(standard_user)
    base = live_server.url
    unexpected = []

    def local_only(route):
        if route.request.url.startswith((base + "/", "blob:", "data:")):
            route.continue_()
        else:
            unexpected.append(route.request.url)
            route.abort()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ["FLOWDOW_TEST_CHROMIUM"], chromium_sandbox=True
        )
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ru-RU")
        page.context.route("**/*", local_only)
        cookie = settings.SESSION_COOKIE_NAME
        page.context.add_cookies(
            [{"name": cookie, "value": client.cookies[cookie].value, "url": base}]
        )
        page.goto(base + reverse("templates_manager:editor"))
        page.locator("#save:enabled").wait_for()
        canvas = page.frame(name="frameEditor").locator("#id_main_view").bounding_box()
        x = canvas["x"] + canvas["width"] / 2
        y = canvas["y"] + 106
        page.mouse.click(x, y)
        page.keyboard.insert_text("Справка выдана ")
        page.keyboard.press("Enter")
        page.keyboard.insert_text("Группа ")
        # Import a table in another tab without reloading or losing the two lines.
        with page.context.expect_page() as popup:
            page.click("#import")
        other = popup.value
        other.set_input_files(
            "#id_file",
            {
                "name": "people.csv",
                "mimeType": "text/csv",
                "buffer": make_csv_bytes([["ФИО", "Группа"], ["Иванов", "ИС-21"]]),
            },
        )
        other.fill("#id_name", "Сотрудники")
        other.click("#dataSourceUploadForm [type=submit]")
        page.locator("#columns button").first.wait_for()
        other.close()
        page.bring_to_front()
        # Drop onto line one while the insertion caret is on line two.
        page.locator("#columns button").first.hover()
        page.mouse.down()
        page.mouse.move(x + 30, y, steps=20)
        page.mouse.move(x, y, steps=6)
        page.mouse.up()
        page.mouse.click(x, y + 38)
        page.fill("#search", "груп")
        page.locator("#columns button").first.click()
        # Typing immediately after click-inserting a variable must still go into the editor.
        page.keyboard.insert_text(" конец")
        page.keyboard.press("Control+s")
        page.fill("#name", "Справка")
        # Cancelling the save dialog must not break reopening it.
        page.keyboard.press("Escape")
        page.keyboard.press("Control+s")
        page.fill("#name", "Справка")
        page.click("#confirm-save")
        page.wait_for_url("**/mapping/create/**")
        browser.close()

    assert not unexpected
    template = Template.objects.get()
    with template.file.open() as file:
        assert [paragraph.text for paragraph in Document(file).paragraphs] == [
            "Справка выдана {{ ФИО }}",
            "Группа {{ Группа }} конец",
        ]
