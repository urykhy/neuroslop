"""Run separately under Xvfb: xvfb-run -a .venv/bin/python -m tests.desktop_smoke."""
import os
import tempfile
import time
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import cherrypy
import webview
import yaml
from openpyxl import Workbook
from PIL import Image

from mailui.attachments import save_attachment
from mailui.config import Settings
from mailui.server import Root, start_server
from mailui.services import Workers
from mailui.store import Store


def main():
    os.environ['no_proxy'] = os.environ['NO_PROXY'] = '127.0.0.1'
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / 'config.yaml'
        configuration = yaml.safe_load((project / 'config.example.yaml').read_text())
        configuration['imap']['trusted_authserv_ids'] = ['mx.example.org']
        config.write_text(yaml.safe_dump(configuration))
        settings = Settings(config)
        store = Store(settings)
        message = EmailMessage()
        message['Subject'] = 'Desktop smoke test'
        message['From'] = 'Alice <alice@example.org>'
        message['To'] = 'me@example.org, Bob <bob@example.org>'
        message['Authentication-Results'] = 'mx.example.org; spf=pass; dkim=pass; dmarc=fail; arc=pass'
        message['Received-SPF'] = 'pass (receiver.example.org)'
        message['Reply-To'] = 'reply@example.net'
        message['X-Example'] = 'one'
        message['X-Example'] = '<b>two</b>'
        message.set_content('<p>Test reading pane</p>'
                            '<table><thead><tr><th>Tracking reference</th><th>Delivery status</th></tr></thead>'
                            '<tbody><tr><td>LONGTRACKINGREFERENCEABC123456789</td><td>On the way</td></tr>'
                            '<tr><td>ANOTHERTRACKINGREFERENCE123456789</td><td>Delivered</td></tr></tbody></table>',
                            subtype='html')
        message.add_attachment(b'Attachment bytes', maintype='application', subtype='octet-stream', filename='report.bin')
        message.add_attachment(b'<p><strong>Formatted preview</strong><img src="https://example.org/a.png">'
                               b'<script>not active</script></p>', maintype='application', subtype='x-download', filename='source.html')
        message.add_attachment('<script>plain text</script> — Отчёт', subtype='plain', charset='windows-1251', filename='notes.txt')
        pdf = Path(tmp) / 'preview.pdf'
        with Image.new('RGB', (40, 30), 'blue') as first, Image.new('RGB', (40, 30), 'green') as second:
            first.save(pdf, save_all=True, append_images=[second])
        message.add_attachment(pdf.read_bytes(), maintype='application', subtype='pdf', filename='preview.pdf')
        workbook = Workbook()
        workbook.active['A1'] = '<b>Cell text</b>'
        workbook.create_sheet('Totals')['A1'] = 42
        spreadsheet = BytesIO()
        workbook.save(spreadsheet)
        workbook.close()
        message.add_attachment(spreadsheet.getvalue(), maintype='application', subtype='octet-stream', filename='report.xlsx')
        store.ingest('INBOX', 1, [(1, message.as_bytes(), 100), (2, b'Subject: Older message\r\n\r\nOlder', 10)])
        store.change(store.list()[0]['id'], {'action': 'labels', 'value': ['Work']})
        workers = Workers(settings, store)
        workers.next_poll_at = time.monotonic() + settings.poll
        root = Root(settings, store, workers, project / 'ui' / 'dist', desktop=True)
        url = start_server(root)
        window = webview.create_window('Mailbox smoke test', url, width=1280, height=800)
        root.api.native_save = lambda mid, ordinal: save_attachment(window, store, mid, ordinal)
        errors = []
        sent_items = []

        def fake_send(_settings, _store, fields):
            sent_items.append(fields)
            return {'sent': True}

        def automate_save_dialog():
            from webview.platforms.gtk import glib, gtk

            def select_destination():
                dialog = next((widget for widget in gtk.Window.list_toplevels()
                               if isinstance(widget, gtk.FileChooserDialog) and widget.get_visible()), None)
                if dialog is None:
                    return True
                dialog.set_current_folder(tmp)
                dialog.set_current_name('saved-report.bin')
                glib.timeout_add(400, lambda: (dialog.response(gtk.ResponseType.OK), False)[1])
                return False

            glib.timeout_add(100, select_destination)

        def wait_for(script, expected):
            for _ in range(40):
                result = window.run_js(script)
                if result == expected:
                    return
                time.sleep(0.2)
            raise AssertionError(f'Expected {expected!r}; got {result!r}')

        def check():
            try:
                wait_for('document.querySelector(".subject")?.textContent ?? ""', 'Desktop smoke test')
                wait_for('document.querySelector(".sidebar-tools .storage-button + .sync-now") ? "same row" : ""', 'same row')
                wait_for('Array.from(document.querySelectorAll(".sidebar-tools button, .thread-toggle, .density-toggle, .layout-toggle")).every(b => '
                         'b.querySelector("svg") && b.getAttribute("aria-label") && !b.textContent.trim()).toString()', 'true')
                wait_for('document.querySelector(".view-tools .density-toggle + .layout-toggle:last-child") ? "adjacent" : ""', 'adjacent')
                window.run_js('window.standardRowHeight = document.querySelector(".list tbody tr").getBoundingClientRect().height; '
                              'document.querySelector(".density-toggle").click(); "compact"')
                wait_for('document.querySelector(".density-toggle")?.getAttribute("aria-pressed")', 'true')
                wait_for('getComputedStyle(document.querySelector(".list tbody td")).paddingBlockStart', '1px')
                wait_for('(document.querySelector(".list tbody tr").getBoundingClientRect().height < window.standardRowHeight).toString()', 'true')
                window.run_js('document.querySelector(".density-toggle").click(); "standard"')
                wait_for('(document.querySelector(".list tbody tr").getBoundingClientRect().height === window.standardRowHeight).toString()', 'true')
                window.run_js('document.querySelector(".density-toggle").click(); "compact again"')
                window.run_js('document.querySelector(".storage-button").click(); "statistics"')
                wait_for('document.querySelector(".storage-dialog[open] h2")?.textContent', 'Storage statistics')
                wait_for('getComputedStyle(document.querySelector(".list")).scrollbarWidth', 'none')
                wait_for('document.querySelector(".storage-dialog tbody td")?.textContent', '2')
                window.run_js('document.querySelector(".storage-dialog header button").click(); "close"')
                wait_for('document.querySelector(".storage-dialog") ? "open" : "closed"', 'closed')
                wait_for('getComputedStyle(document.querySelector(".list")).scrollbarWidth', 'auto')
                wait_for('document.querySelector(".sync-now")?.title', 'Sync now')
                wait_for('document.querySelector(".sync-status-row small + .sync-countdown") ? "inline" : ""', 'inline')
                wait_for('document.querySelector(".sync-countdown")?.textContent.trim() === "" ? "ring only" : ""', 'ring only')
                wait_for('/^Next sync in \\d+:\\d{2}$/.test(document.querySelector(".sync-countdown")?.title).toString()', 'true')
                window.run_js('window.firstSyncTooltip = document.querySelector(".sync-countdown").title; "tooltip"')
                wait_for('(document.querySelector(".sync-countdown")?.title !== window.firstSyncTooltip).toString()', 'true')
                window.run_js('window.gaugeStart = Number(document.querySelector(".sync-gauge-progress").getAttribute("stroke-dashoffset")); "gauge"')
                wait_for('(Number(document.querySelector(".sync-gauge-progress").getAttribute("stroke-dashoffset")) > window.gaugeStart).toString()', 'true')
                window.run_js('document.querySelector(".sync-now").click(); "sync"')
                wait_for('document.querySelector(".sync-now:disabled")?.title', 'Syncing…')
                wait_for('document.querySelector(".sync-state small")?.textContent.trim()', 'Checking for new mail…')
                assert workers.poll_wake.wait(2)
                wait_for('document.querySelector(".sync-countdown") ? "visible" : "hidden"', 'hidden')
                wait_for('document.querySelector(".page-number")?.textContent.trim().replace(/\\s+/g, " ")', 'Page 1 of 1')
                wait_for('document.querySelector(".sidebar nav button.active .unread-count")?.textContent', '2')
                wait_for('document.querySelector("#sidebar-folders .unread-count")?.textContent', '2')
                wait_for('getComputedStyle(document.querySelector("#sidebar-folders .unread-count")).borderRadius', '999px')
                wait_for('document.querySelectorAll(".pages button:disabled").length.toString()', '2')
                wait_for('getComputedStyle(document.querySelector(".compose-button")).backgroundColor', 'rgb(124, 58, 237)')
                wait_for('getComputedStyle(document.querySelector(".sidebar")).backgroundColor', 'rgb(245, 243, 255)')
                wait_for('getComputedStyle(document.querySelector(".brand")).color', 'rgb(30, 27, 75)')
                wait_for('getComputedStyle(document.querySelector(".label-chip")).borderInlineStartColor', 'rgb(37, 99, 235)')
                window.run_js('document.querySelectorAll(".section-toggle").forEach(b => b.click()); "collapse"')
                wait_for('[...document.querySelectorAll(".section-toggle")].filter(b => b.getAttribute("aria-expanded") === "false").length.toString()', '3')
                wait_for('document.querySelector("#sidebar-labels").hidden ? "hidden" : ""', 'hidden')
                wait_for('document.querySelector("#sidebar-folders").hidden ? "hidden" : ""', 'hidden')
                window.run_js('document.querySelector("[aria-controls=sidebar-search_folders]").click(); "expand"')
                wait_for('document.querySelector("#sidebar-search_folders").hidden ? "hidden" : "open"', 'open')
                window.run_js('document.querySelector(".compose-button").click(); "compose"')
                wait_for('document.querySelector(".compose-window:not([aria-modal])") ? "nonmodal" : ""', 'nonmodal')
                wait_for('getComputedStyle(document.querySelector(".compose-window input[type=file]")).borderTopStyle', 'dashed')
                wait_for('document.querySelector(".compose-window .editor-primary svg") ? "styled" : ""', 'styled')
                wait_for('document.querySelector(".compose-to-row .compose-address-tools button:last-child")?.textContent', 'Bcc')
                wait_for('getComputedStyle(document.querySelector(".compose-address-tools")).borderTopLeftRadius', '999px')
                wait_for('document.querySelectorAll(".compose-window .resize-grip").length.toString()', '1')
                wait_for('getComputedStyle(document.querySelector(".resize-grip")).right', '0px')
                wait_for('getComputedStyle(document.querySelector(".resize-grip")).bottom', '0px')
                wait_for('[...document.querySelectorAll(".compose-window label")].map(x => x.textContent.trim()).join(",")',
                         'To,Subject,Message,Attachments')
                window.run_js('(() => { const body = document.querySelector(".compose-window textarea"); body.value = "Keep this in progress"; '
                              'body.dispatchEvent(new Event("input", {bubbles:true})); })(); "typed"')
                window.run_js('Array.from(document.querySelectorAll("nav button")).find(b => b.textContent.includes("Sent")).click(); "browse"')
                wait_for('document.querySelector("main h1")?.textContent', 'Sent')
                wait_for('document.querySelector(".compose-window textarea")?.value', 'Keep this in progress')
                window.run_js('document.querySelector(".resize-grip").dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowRight", bubbles:true})); "resize"')
                wait_for('getComputedStyle(document.querySelector(".compose-window")).width', '562px')
                window.run_js('window.composeStart = document.querySelector(".compose-window textarea").clientHeight; '
                              'document.querySelector(".resize-grip").dispatchEvent(new KeyboardEvent("keydown", '
                              '{key:"ArrowDown", bubbles:true})); "resize"')
                wait_for('document.querySelector(".compose-window textarea").clientHeight >= window.composeStart + 30 ? "grew" : ""', 'grew')
                window.run_js('document.querySelector(".resize-grip").dispatchEvent(new KeyboardEvent("keydown", '
                              '{key:"ArrowUp", bubbles:true})); "resize"')
                wait_for('document.querySelector(".compose-window textarea").clientHeight <= window.composeStart ? "shrank" : ""', 'shrank')
                wait_for('document.querySelector(".compose-window textarea").value', 'Keep this in progress')
                window.run_js('window.composeTop = document.querySelector(".compose-window").getBoundingClientRect().top; '
                              'document.querySelector(".move-handle").dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowUp", bubbles:true})); "move"')
                wait_for('document.querySelector(".compose-window").getBoundingClientRect().top < window.composeTop ? "moved" : ""', 'moved')
                window.run_js('document.querySelector(".compose-address-tools button:last-child").click(); "bcc"')
                wait_for('getComputedStyle(document.querySelector(".compose-address-tools button:last-child")).backgroundColor', 'rgb(124, 58, 237)')
                wait_for('[...document.querySelectorAll(".compose-window label")].map(x => x.textContent.trim()).join(",")',
                         'To,Bcc,Subject,Message,Attachments')
                window.run_js('document.querySelector(".compose-address-tools button").click(); "cc"')
                wait_for('[...document.querySelectorAll(".compose-window label")].map(x => x.textContent.trim()).join(",")',
                         'To,Cc,Bcc,Subject,Message,Attachments')
                window.run_js('(() => { const labels = [...document.querySelectorAll(".compose-window label")]; '
                              'for (const [name, value] of [["To", "to@example.org"], ["Cc", "cc@example.org"], ["Bcc", "bcc@example.org"]]) { '
                              'const input = labels.find(label => label.textContent.trim() === name).querySelector("input"); '
                              'input.value = value; input.dispatchEvent(new Event("input", {bubbles:true})); } })(); "typed"')
                window.run_js('document.querySelectorAll(".compose-address-tools button").forEach(b => b.click()); "hide"')
                wait_for('[...document.querySelectorAll(".compose-window label")].map(x => x.textContent.trim()).join(",")',
                         'To,Subject,Message,Attachments')
                window.run_js('document.querySelector(".compose-address-tools button:last-child").click(); "show"')
                wait_for('[...document.querySelectorAll(".compose-window label")].find(x => x.textContent.trim() === "Bcc")?.querySelector("input").value ?? ""',
                         'bcc@example.org')
                window.run_js('document.querySelector(".compose-address-tools button:last-child").click(); "hide"')
                window.run_js('document.querySelector(".compose-window footer button").click(); "send"')
                wait_for('document.querySelector(".compose-window") ? "open" : "closed"', 'closed')
                assert [(item['to'], item['cc'], item['bcc']) for item in sent_items] == [('to@example.org', '', '')]
                window.run_js('Array.from(document.querySelectorAll("nav button")).find(b => b.textContent.includes("Travel")).click(); "selected"')
                wait_for('document.querySelector("main h1")?.textContent', 'Travel')
                wait_for('document.querySelectorAll(".search-folder-actions .reader-button svg").length.toString()', '2')
                window.run_js('document.querySelector(".search-folder-edit").click(); "edit"')
                wait_for('document.querySelector(".editor-dialog footer button:last-child")?.textContent.trim()', 'Save')
                wait_for('getComputedStyle(document.querySelector(".search-window textarea")).backgroundColor', 'rgb(245, 243, 255)')
                window.run_js('const field = document.querySelector("[role=dialog] input"); field.value = "Trips"; '
                              'field.dispatchEvent(new Event("input", {bubbles:true})); '
                              'document.querySelector("[role=dialog] .primary").click(); "save"')
                wait_for('document.querySelector("main h1")?.textContent', 'Trips')
                assert Settings(config).searches() == {'Trips': 'subject:vacation'}
                window.run_js('document.querySelector(".search-folder-delete").click(); "delete"')
                wait_for('document.querySelector("[role=dialog] h2")?.textContent', 'Delete search folder?')
                window.run_js('document.querySelector("[role=dialog] .primary").click(); "confirmed"')
                wait_for('document.querySelector("main h1")?.textContent', 'All mail')
                wait_for('document.querySelector(".search-folder-actions") ? "visible" : "hidden"', 'hidden')
                assert not Settings(config).searches()
                window.run_js('document.querySelector("[data-sort=subject]").click(); "subject"')
                wait_for('document.querySelector("th[aria-sort] button")?.dataset.sort', 'subject')
                window.run_js('document.querySelector("[data-sort=subject]").click(); "reverse"')
                wait_for('document.querySelector(".subject")?.textContent ?? ""', 'Older message')
                window.run_js('document.querySelector("[data-sort=date]").click(); "date"')
                wait_for('document.querySelector(".subject")?.textContent ?? ""', 'Desktop smoke test')
                window.run_js('document.querySelector(".pane-divider").dispatchEvent(new KeyboardEvent("keydown", {key:"End", bubbles:true})); "resized"')
                wait_for('getComputedStyle(document.querySelector(".panes")).getPropertyValue("--mail-list-width").trim()', '75%')
                wait_for('getComputedStyle(document.querySelector(".panes")).gridTemplateColumns.split(" ")[1]', '8px')
                wait_for('document.querySelector("tbody tr .star").getAttribute("aria-pressed")', 'true')
                window.run_js('document.querySelector("tbody tr .star").click(); "unstarred"')
                wait_for('document.querySelector("tbody tr .star").getAttribute("aria-pressed")', 'false')
                wait_for('document.querySelector(".empty-reader") ? "empty" : "open"', 'empty')
                window.run_js('document.querySelector("tbody tr td:nth-child(3)").click(); "clicked"')
                wait_for('document.querySelector(".email-html p")?.textContent ?? ""', 'Test reading pane')
                window.run_js('document.querySelector(".layout-toggle").click(); "stacked"')
                wait_for('document.querySelector(".pane-divider")?.getAttribute("aria-orientation")', 'horizontal')
                wait_for('(document.querySelector(".reader").getBoundingClientRect().top >= '
                         'document.querySelector(".list").getBoundingClientRect().bottom + 7).toString()', 'true')
                window.run_js('document.querySelector(".pane-divider").dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowDown", bubbles:true})); "taller"')
                wait_for('document.querySelector(".pane-divider")?.getAttribute("aria-valuenow")', '47')
                window.run_js('document.querySelector(".layout-toggle").click(); "side by side"')
                wait_for('document.querySelector(".pane-divider")?.getAttribute("aria-valuenow")', '75')
                wait_for('document.querySelector(".email-html p")?.textContent ?? ""', 'Test reading pane')
                wait_for('document.querySelector("#sidebar-folders .unread-count")?.textContent', '1')
                wait_for('document.querySelector(".message-title .auth-mark")?.textContent', '!')
                wait_for('document.querySelector(".message-title .auth-status + h2")?.textContent', 'Desktop smoke test')
                wait_for('document.querySelector(".auth-popover") ? "open" : "closed"', 'closed')
                window.run_js('document.querySelector(".auth-status").dispatchEvent(new PointerEvent("pointerenter", '
                              '{pointerType:"mouse"})); "hover"')
                wait_for('document.querySelector(".result.pass[data-method=spf] dd")?.textContent ?? ""', 'pass')
                wait_for('document.querySelector(".result.caution[data-method=dmarc] dd")?.textContent ?? ""', 'fail')
                wait_for('document.querySelector("[data-method=received-spf]")?.textContent.includes("unverified").toString() ?? ""', 'true')
                wait_for('document.querySelector("[data-method=reply-to]")?.textContent', 'Different Reply-To domain')
                window.run_js('window.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape"})); "hide"')
                wait_for('document.querySelector(".auth-popover") ? "open" : "closed"', 'closed')
                window.run_js('document.querySelector(".auth-status").dispatchEvent(new PointerEvent("pointerleave")); '
                              'document.querySelector(".auth-mark").focus(); "focus"')
                wait_for('document.querySelector(".auth-mark")?.getAttribute("aria-expanded")', 'true')
                window.run_js('document.querySelector(".auth-mark").blur(); "unfocus"')
                wait_for('document.querySelector(".auth-popover") ? "open" : "closed"', 'closed')
                window.run_js('document.querySelector(".headers-toggle").click(); "show"')
                wait_for('document.querySelector("#message-headers pre")?.textContent.includes("X-Example: one\\nX-Example: <b>two</b>").toString() ?? ""', 'true')
                wait_for('document.querySelector("#message-headers b") ? "markup" : "text"', 'text')
                window.run_js('document.querySelector(".headers-toggle").click(); "hide"')
                wait_for('document.querySelector("#message-headers") ? "open" : "hidden"', 'hidden')
                wait_for('document.querySelector(".actions .reader-button.featured svg") ? "styled" : ""', 'styled')
                window.run_js('Array.from(document.querySelectorAll(".actions button")).find(b => b.textContent.trim() === "Reply all").click(); "reply"')
                wait_for('[...document.querySelectorAll(".compose-window label")].find(x => x.textContent.trim() === "Cc")?.querySelector("input").value ?? ""',
                         'Bob <bob@example.org>')
                window.run_js('document.querySelector(".compose-window header > .reader-button").click(); "close"')
                wait_for('getComputedStyle(document.querySelector(".email-html thead")).position', 'static')
                wait_for('getComputedStyle(document.querySelector(".email-html td")).overflowWrap', 'normal')
                wait_for('document.querySelector(".email-html td").clientWidth > 150 ? "wide" : "squeezed"', 'wide')
                wait_for('document.querySelector(".email-html").scrollWidth > document.querySelector(".email-html").clientWidth ? "scroll" : "no scroll"', 'scroll')
                wait_for('document.querySelector(".attachment-count")?.textContent', '5')
                wait_for('document.querySelectorAll(".attachment-card .attachment-info strong").length.toString()', '5')
                window.run_js('document.querySelectorAll(".attachment button[aria-expanded]")[0].click(); "preview"')
                wait_for('document.querySelector(".attachment-card.expanded .attachment-preview") ? "inside card" : ""', 'inside card')
                wait_for('document.querySelector(".attachment-preview strong")?.textContent ?? ""', 'Formatted preview')
                wait_for('document.querySelector(".attachment-preview :is(script,img)") ? "active" : "none"', 'none')
                wait_for('document.querySelector(".attachment-preview button") ? "extra button" : "none"', 'none')
                window.run_js('document.querySelectorAll(".attachment button[aria-expanded]")[1].click(); "preview"')
                wait_for('document.querySelector(".attachment-preview pre")?.textContent.trim() ?? ""', '<script>plain text</script> — Отчёт')
                window.run_js('document.querySelectorAll(".attachment button[aria-expanded]")[2].click(); "preview"')
                wait_for('document.querySelector(".attachment-preview img")?.naturalWidth > 0 ? "loaded" : ""', 'loaded')
                window.run_js('document.querySelector(".preview-pages button:last-child").click(); "next"')
                wait_for('document.querySelector(".attachment-preview img")?.alt ?? ""', 'preview.pdf, page 2')
                window.run_js('document.querySelectorAll(".attachment button[aria-expanded]")[3].click(); "xlsx"')
                wait_for('document.querySelector(".sheet-preview td")?.textContent', '<b>Cell text</b>')
                window.run_js('const sheet = document.querySelector(".attachment-preview select"); '
                              'sheet.selectedIndex = 1; sheet.dispatchEvent(new Event("change", {bubbles: true})); "switch sheet"')
                wait_for('document.querySelector(".sheet-preview td")?.textContent', '42')
                window.run_js('document.querySelector(".attachment button[aria-expanded=true]").click(); "hide"')
                wait_for('document.querySelector(".attachment-preview") ? "open" : "hidden"', 'hidden')
                automate_save_dialog()
                window.run_js('document.querySelector(".attachment button").click(); "clicked"')
                wait_for('document.querySelector(".banner[role=status]")?.textContent.includes("Attachment saved").toString() ?? ""', 'true')
                assert (Path(tmp) / 'saved-report.bin').read_bytes() == b'Attachment bytes'
                wait_for('document.querySelector(".actions button:last-child")?.textContent.trim()', 'Delete')
                wait_for('Array.from(document.querySelectorAll(".actions button")).some(b => b.textContent.trim() === "Close").toString()', 'false')
                wait_for('getComputedStyle(document.querySelector(".actions .back-to-list")).display', 'none')
                wait_for('Math.abs(document.querySelector(".actions .delete-message").getBoundingClientRect().right - '
                         'document.querySelector(".actions").getBoundingClientRect().right) < 2 ? "right" : ""', 'right')
                window.run_js('document.querySelector(".actions .delete-message").click(); "clicked"')
                wait_for('document.querySelector(".banner[role=status]")?.textContent.includes("moved to Trash").toString() ?? ""', 'true')
                window.run_js('Array.from(document.querySelectorAll("nav button")).find(b => b.textContent.includes("Trash")).click(); "clicked"')
                wait_for('document.querySelector(".subject")?.textContent ?? ""', 'Desktop smoke test')
                assert Settings(config).ui_preferences() == {'mail_list_percent': 75, 'mail_list_height_percent': 47,
                                                            'mail_layout': 'side_by_side', 'compact_list': True, 'threaded': False, 'sort_column': 'date',
                                                            'sort_order': 'desc', 'collapsed_sections': ['folders', 'labels']}
                store.ingest('Extra', 1, [(uid, f'Subject: Page fixture {uid}\\n\\nBody'.encode(), 200 + uid)
                                         for uid in range(1, 101)])
                window.run_js('Array.from(document.querySelectorAll("nav button")).find(b => b.textContent.includes("All mail")).click(); "all"')
                wait_for('document.querySelector(".page-number")?.textContent.trim().replace(/\\s+/g, " ")', 'Page 1 of 2')
                window.run_js('document.querySelector(".pages button:last-child").click(); "next"')
                wait_for('document.querySelector(".page-number")?.textContent.trim().replace(/\\s+/g, " ")', 'Page 2 of 2')
                wait_for('document.querySelector(".subject")?.textContent', 'Older message')
                wait_for('document.querySelector(".pages button:last-child").disabled.toString()', 'true')
                window.run_js('document.querySelector(".pages button:first-child").click(); "previous"')
                wait_for('document.querySelector(".page-number")?.textContent.trim().replace(/\\s+/g, " ")', 'Page 1 of 2')
                wait_for('(() => { const list = document.querySelector(".list"); '
                         'return (list.offsetWidth - list.clientWidth === 10).toString(); })()', 'true')
                window.run_js('document.querySelector("[aria-label=\\"Save search folder\\"]").click(); "new search"')
                wait_for('document.querySelector(".search-window:not([aria-modal])")?.getAttribute("aria-label")', 'New search folder')
                wait_for('document.querySelector(".view-title h1")?.textContent', 'Search preview')
                wait_for('document.querySelector(".list .empty")?.textContent', 'Type a query to preview matching messages.')
                window.run_js('const query = document.querySelector(".search-window textarea"); query.value = "subject:fixture"; '
                              'query.dispatchEvent(new Event("input", {bubbles:true})); '
                              'window.queryHeight = query.clientHeight; window.searchWidth = document.querySelector(".search-window").clientWidth; '
                              'const grip = document.querySelector(".search-window .resize-grip"); '
                              'grip.setPointerCapture = () => {}; '  # Synthetic events have no active pointer to capture.
                              'for (const [type, x, y] of [["pointerdown", 0, 0], ["pointermove", 32, 32], ["pointerup", 32, 32]]) '
                              'grip.dispatchEvent(new PointerEvent(type, {pointerId:1, button:0, clientX:x, clientY:y, bubbles:true})); "resize"')
                wait_for('(document.querySelector(".search-window textarea").clientHeight > window.queryHeight && '
                         'document.querySelector(".search-window").clientWidth > window.searchWidth).toString()', 'true')
                wait_for('document.querySelector(".list .subject")?.textContent.startsWith("Page fixture").toString()', 'true')
                wait_for('(() => { const list = document.querySelector(".list"); '
                         'return (list.offsetWidth - list.clientWidth === 10).toString(); })()', 'true')
                wait_for('(() => { const editor = document.querySelector(".search-window"); '
                         'const list = document.querySelector(".list").getBoundingClientRect(); '
                         'const x = list.right - 5, y = list.top + 65; const style = editor.style.cssText; '
                         'editor.style.left = `${x - 40}px`; editor.style.top = `${y - 30}px`; '
                         'const onTop = document.elementFromPoint(x, y)?.closest(".search-window") === editor; '
                         'editor.style.cssText = style; return onTop.toString(); })()', 'true')
                window.run_js('document.querySelector(".list").scrollTop = 100; "scroll while editing"')
                wait_for('(document.querySelector(".list").scrollTop > 0).toString()', 'true')
                window.run_js('document.querySelector(".list").scrollTop = 0; "reset scroll"')
                wait_for('(() => { const row = document.querySelector(".list tbody tr"); const r = row.getBoundingClientRect(); '
                         'return (document.elementFromPoint(r.left + 10, r.top + r.height / 2)?.closest("tr") === row).toString(); })()', 'true')
                window.run_js('document.querySelector(".list .subject").click(); "read while editing"')
                wait_for('document.querySelector(".message-title h2")?.textContent.startsWith("Page fixture").toString()', 'true')
                wait_for('document.querySelector(".search-window textarea")?.value', 'subject:fixture')
                window.run_js('(() => { const field = document.querySelector(".search-window textarea"); field.value = "subject:older"; '
                              'field.dispatchEvent(new Event("input", {bubbles:true})); })(); "type query"')
                wait_for('document.querySelector(".list .subject")?.textContent', 'Older message')
                wait_for('document.querySelectorAll(".list .subject").length.toString()', '1')
                assert not Settings(config).searches()
                window.run_js('document.querySelector(".search-window header > .reader-button").click(); "close search"')
                wait_for('document.querySelector(".search-window") ? "open" : "closed"', 'closed')
                wait_for('document.querySelector(".view-title h1")?.textContent', 'All mail')
                wait_for('document.querySelector(".list .subject")?.textContent.startsWith("Page fixture").toString()', 'true')
                store.ingest('Extra', 1, [
                    (101, b'Subject: Conversation starter\nMessage-ID: <root@example.org>\n\nEarlier body', 1000),
                    (102, b'Subject: Conversation answer\nMessage-ID: <answer@example.org>\n'
                          b'In-Reply-To: <root@example.org>\n\nNew reply body', 1010),
                ])
                root_id = next(message['id'] for message in store.list() if message['subject'] == 'Conversation starter')
                store.change(root_id, {'action': 'read', 'value': True})
                window.run_js('document.querySelector(".thread-toggle").click(); "thread on"')
                wait_for('document.querySelector(".thread-toggle")?.getAttribute("aria-pressed")', 'true')
                wait_for('document.querySelector(".list .subject")?.textContent', 'Conversation starter')
                wait_for('document.querySelector(".list tbody tr .thread-count")?.textContent', '2')
                wait_for('[...document.querySelectorAll(".list .subject")].some(b => b.textContent === "Conversation answer").toString()', 'false')
                unread_after_open = store.sidebar_counts()['folders']['Extra'] - 1
                window.run_js('document.querySelector(".list .subject").click(); "open thread"')
                wait_for('[...document.querySelectorAll(".thread-summary")].map(b => b.getAttribute("aria-expanded")).join(",")', 'false,true')
                wait_for('document.querySelector(".thread-content .email-plain")?.textContent.trim()', 'New reply body')
                wait_for('document.querySelector(".thread-message:last-child").classList.contains("has-unread").toString()', 'false')
                wait_for('document.querySelector(".list tbody tr.chosen").classList.contains("unread").toString()', 'false')
                wait_for('[...document.querySelectorAll("#sidebar-folders button")].find(b => b.textContent.includes("Extra"))'
                         '.querySelector(".unread-count")?.textContent', str(unread_after_open))
                assert next(message for message in store.thread_members(root_id) if message['subject'] == 'Conversation answer')['is_read']
                window.run_js('document.querySelector(".thread-summary").click(); "expand old"')
                wait_for('document.querySelector(".thread-content .email-plain")?.textContent.trim()', 'Earlier body')
                window.run_js('document.querySelector(".thread-toggle").click(); "thread off"')
                wait_for('document.querySelector(".list .subject")?.textContent', 'Conversation answer')
                window.run_js('document.querySelector(".thread-toggle").click(); "thread on again"')
                wait_for('document.querySelector(".list .subject")?.textContent', 'Conversation starter')
                window.run_js('document.querySelector(".list .subject").click(); "open read thread"')
                wait_for('[...document.querySelectorAll(".thread-summary")].map(b => b.getAttribute("aria-expanded")).join(",")', 'false,true')
                wait_for('document.querySelector(".thread-content .email-plain")?.textContent.trim()', 'New reply body')
                window.run_js('[...document.querySelectorAll(".thread-tools button")].find(b => b.ariaLabel === "Expand all messages").click(); "expand all"')
                wait_for('[...document.querySelectorAll(".thread-content .email-plain")].map(p => p.textContent.trim()).join(",")', 'Earlier body,New reply body')
                wait_for('document.querySelector(".thread-tools button:first-child").disabled.toString()', 'true')
                window.run_js('[...document.querySelectorAll(".thread-message:first-of-type .actions button")]'
                              '.find(b => b.textContent.trim() === "Mark unread").click(); "mark earlier unread"')
                wait_for('document.querySelector(".thread-message:first-of-type.has-unread") ? "unread" : "read"', 'unread')
                window.run_js('[...document.querySelectorAll(".thread-tools button")].find(b => b.ariaLabel === "Collapse all messages").click(); "collapse all"')
                wait_for('[...document.querySelectorAll(".thread-summary")].map(b => b.getAttribute("aria-expanded")).join(",")', 'false,false')
                wait_for('document.querySelector(".thread-tools button:last-child").disabled.toString()', 'true')
                store.ingest('Extra', 1, [(103, b'Subject: Standalone message\n\nSingle body', 1020)])
                wait_for('document.querySelector(".list .subject")?.textContent', 'Standalone message')
                wait_for('[...document.querySelectorAll(".thread-summary")].map(b => b.getAttribute("aria-expanded")).join(",")', 'false,false')
                assert not store.detail(root_id)['is_read']
                window.run_js('document.querySelector(".thread-tools button:first-child").click(); "reopen all"')
                wait_for('document.querySelector(".thread-message:first-of-type").classList.contains("has-unread").toString()', 'false')
                assert store.detail(root_id)['is_read']
                window.run_js('document.querySelector(".list .subject").click(); "open singleton"')
                wait_for('document.querySelector(".reader:not(.thread-reader) .email-plain")?.textContent.trim()', 'Single body')
                wait_for('document.querySelector(".thread-toggle")?.getAttribute("aria-pressed")', 'true')
                wait_for('[...document.querySelectorAll(".reader .actions button")].some(b => b.textContent.trim() === "Mark unread").toString()', 'true')
                window.run_js('[...document.querySelectorAll(".reader .actions button")].find(b => b.textContent.trim() === "Mark unread").click(); "mark unread"')
                wait_for('[...document.querySelectorAll(".reader .actions button")].some(b => b.textContent.trim() === "Mark read").toString()', 'true')
                print('Desktop smoke passed: search, pagination, threads, sidebar, headers, compose, previews, attachments, and Trash', flush=True)
            except Exception as exc:
                errors.append(exc)
            finally:
                window.destroy()

        try:
            with patch('mailui.server.smtp_send', side_effect=fake_send):
                webview.start(check, gui='gtk', private_mode=True)
        finally:
            cherrypy.engine.exit()
        if errors:
            raise errors[0]


if __name__ == '__main__':
    main()
