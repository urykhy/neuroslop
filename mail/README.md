# Mailbox

Mailbox is a single-account desktop mail client for Debian 13. Its Svelte UI is based on `project-bolt-sb1-sg1ze6ch.zip`, served by CherryPy on an automatically selected `127.0.0.1` port, and displayed in a pywebview GTK window. Mail is indexed locally using SQLite FTS5. No sign-in screen or separate search service is needed.

## Debian setup

Install the native dependencies:

```sh
sudo apt-get update
sudo apt-get install -y python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
  poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus
```

Create the virtual environment with Debian's Python 3.13 so it can load the system GTK bindings. If `.venv` already exists and uses a different Python or was copied from another machine, move it aside before running these commands:

```sh
uv venv --python /usr/bin/python3.13 --system-site-packages
uv sync --locked --extra desktop
.venv/bin/python -c 'from webview.platforms import gtk'
```

The last command checks the GTK backend without opening a window. If your existing `.venv` already uses Debian's Python but cannot import `gi`, set `include-system-site-packages = true` in `.venv/pyvenv.cfg`. `uv run --extra desktop` installs pywebview, but does not make Debian's GTK bindings visible to an isolated environment.

Build the frontend with Node.js 20.19+ or 22.12+ and npm. Set up your YAML and launch from the repository root:

```sh
npm --prefix ui ci
npm --prefix ui run build
install -m 600 config.example.yaml config.yaml  # First run only; this overwrites the target.
# Edit config.yaml with your IMAP and SMTP settings.
.venv/bin/python main.py
```

You can also launch with `uv run --locked --extra desktop python main.py`. Use `--config /path/to/config.yaml` for another file, or `--browser` to launch without the native GTK window. Keep the YAML private: it contains mail credentials. Don't commit it. Restart after manually editing configuration. Search folders created, edited, or deleted in the UI are written back atomically; YAML comments and formatting may change on a save. The database path is relative to the YAML file by default. Back up both files if you want to preserve local mail and settings.

### Headless service

Run `.venv/bin/python main.py --headless --config config.yaml` to keep IMAP polling, OCR, and the HTTP service running without importing desktop or browser-launch modules. `--serve` is an alias. For a headless-only source install, use `uv sync --locked` without the `desktop` extra and skip the GTK/WebKit packages. The process stays in the foreground and prints the URL for opening the interface in a browser. Set the listening address and port in YAML:

```yaml
server:
  host: 127.0.0.1
  port: 8765
```

These are the defaults in headless mode. `localhost` (IPv4) and `::1` (IPv6) are also supported. Mailbox has no network login, so it rejects non-loopback bind addresses. Do not expose the port directly. For remote personal access, use an SSH local port forward to the same address and port. Desktop mode still chooses its own loopback port; `--sync-once` runs a single poll without starting a server.

#### Run headless in Docker (Linux)

```sh
docker build -t mailbox-headless .
mkdir -p mailbox-data
(umask 077; set -C; cat config.example.yaml > mailbox-data/config.yaml)
# Edit mailbox-data/config.yaml with your mail settings.
docker run --rm --name mailbox --network host --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD/mailbox-data,dst=/data" mailbox-headless
```

Open `http://127.0.0.1:8765/` (or the configured loopback URL) in your browser. Use Linux host networking rather than publishing a Docker port: the service still binds only to loopback. Keep the mounted directory writable by the container user so Mailbox can persist its database and atomically update `config.yaml`. Don't run this command as root.

### IMAP read status

Read/unread changes are local by default. To send them to the server, set `update_read_status: true` under `imap:` in `config.yaml` and restart Mailbox. Opening an unread message or marking it read/unread then queues a change to the IMAP `\Seen` flag for its known copies in configured folders. Mailbox retries failed updates on subsequent polls. Changes made by other mail clients aren't imported, and polling itself doesn't mark messages as read.

If you're upgrading an existing database, Mailbox matches older messages to their IMAP copies as they appear in the configured sync window. Messages outside that window that haven't been matched can still be marked read or unread locally.

### Gmail IMAP with OAuth 2.0

Password auth remains the default. To use Gmail OAuth instead, replace the IMAP credentials and host in `config.yaml` with the following (you can keep your existing folder and polling settings):

```yaml
imap:
  host: imap.gmail.com
  port: 993
  tls: ssl
  username: you@gmail.com
  auth: gmail_oauth2
  oauth:
    client_id: your-google-oauth-client-id
    client_secret: your-google-oauth-client-secret
    # refresh_token: optional; Mailbox writes this after you connect
  folders: [INBOX]
```

For **Connect Gmail** in the sidebar, create a **Desktop app** OAuth client in Google Cloud. Put its ID and secret in the YAML and set `username` to the Google account’s primary email address. If your consent screen is in Testing, add that account as a test user. Start Mailbox, click **Connect Gmail**, then select the account and allow the requested Gmail access in your default browser. Return to Mailbox when the browser confirms success. Mailbox verifies the selected account, saves the refresh token to the local YAML, and starts syncing. No copy/paste of authorization codes or tokens is needed. In headless mode, or if the desktop app cannot open the browser, click the link field in the sidebar to select the sign-in URL and copy it into your browser on the same machine. The link expires after five minutes; click **Restart Google sign-in** to generate a fresh one. If the credential expires, use **Reconnect Gmail** when sync reports an error.

A **Web application** OAuth client (including one configured for Playground) is not interchangeable with a Desktop app client for this loopback flow. You can still obtain the refresh token outside Mailbox using your Google OAuth client, the `https://mail.google.com/` scope, and offline access. For example, use [Google's OAuth 2.0 Playground](https://developers.google.com/oauthplayground/) with your own Web OAuth client credentials and `https://developers.google.com/oauthplayground` registered as a redirect URI. Authorize the same Gmail account listed as `username`, then exchange the authorization code for tokens and copy the refresh token. Google Workspace policy may require administrator approval; Google OAuth apps left in Testing can issue refresh tokens that expire after seven days. Keep these credentials private and restrict the YAML file to your user.

Mailbox refreshes access tokens when needed and keeps them in memory. Gmail IMAP OAuth requires certificate verification and a direct TLS connection to `imap.gmail.com:993`; do not set `ignore_ssl_errors: true` for this mode.

If the Mailbox process cannot reach Google's account-verification or token endpoints directly, add `proxy: http://127.0.0.1:8080` under `imap.oauth` (alongside `client_id` and `client_secret`), restart, and click **Reconnect Gmail**. Use the address of an HTTP CONNECT proxy reachable from the Mailbox process. This proxies the authorization-code exchange, account verification, and token refresh; Google HTTPS certificates are still verified. It does not proxy IMAP, SMTP, or sign-in in your browser. Configure the browser's proxy separately if needed and keep the `127.0.0.1` callback local. Without `imap.oauth.proxy`, backend requests use the standard `HTTPS_PROXY` environment setting if present. `NO_PROXY` exclusions apply in both cases.

### Send through Gmail with OAuth 2.0

To send with the same connected Gmail account, replace your entire `smtp:` section with:

```yaml
smtp:
  auth: gmail_oauth2
```

Restart Mailbox. It uses the OAuth credentials from `imap:` without a second sign-in or SMTP password. The default is `smtp.gmail.com:587` with STARTTLS and certificate verification; set `tls: ssl` to use port 465 instead. An explicit SMTP `username` must match the IMAP account. Set `from_address` only if you want to use an address Gmail has already authorized the account to send from. Password SMTP remains supported for other configurations.

#### Use a temporary token from OAuth Playground

If you have a temporary **Access token** from [OAuth Playground](https://developers.google.com/oauthplayground/), you can use it without a Google Cloud client ID, client secret, or refresh token. Authorize `https://mail.google.com/` for the same Gmail account, then put the **Access token** (not the Refresh token, and without a `Bearer` prefix) in your existing `imap:` settings:

```yaml
imap:
  host: imap.gmail.com
  port: 993
  tls: ssl
  ignore_ssl_errors: false
  username: you@gmail.com
  auth: gmail_access_token
  oauth:
    access_token: 'paste-the-access-token-here'
  folders: [INBOX]
```

Restart the app after changing the token. Temporary access tokens typically expire after about an hour and this mode cannot renew them. Keep the token private. SMTP stays configured separately.

### Mail authentication badges

The message reader shows a compact authentication mark before the subject. Hover over it, focus it, or click it for SPF, DKIM, and DMARC details, plus ARC when reported. Set `imap.trusted_authserv_ids` to the exact `Authentication-Results` service ID of **your receiving mail provider**, and only if it removes forged copies of its own authentication headers at the inbound boundary. For example, use `trusted_authserv_ids: [mx.google.com]` for mail received directly by Gmail. Do not add the sender’s domain or trust an ID just because you saw it in a message. The default list is empty, so results are marked **unverified** until you configure it.

Mailbox displays the receiving server's reports; it does not independently rerun DNS or signature checks. A standalone `Received-SPF` header is shown as unverified even if a trusted result is available separately. A DKIM signature is not a pass on its own. The reader also flags a different Reply-To domain; forwarders and mailing lists can trigger warnings legitimately. Even passing DMARC does not prove that a message or its links are safe.

### Storage statistics

Click the **Storage statistics** icon at the bottom of the sidebar to see message and attachment counts and sizes for starred, unstarred, and trashed mail, plus each label and saved search. Each row counts a message only once, even if it belongs to multiple IMAP folders. Labels and saved searches can overlap; they exclude Trash. Message size is the stored raw email (including encoded attachments); attachment size is the decoded file size. The columns are not additive and do not measure database or index overhead.

### Application logging

The terminal logs local mail actions (read/unread, stars, labels, Trash and restore, attachment saves, and SMTP sends), retention activity, and PDF text extraction. Set `logging.level: DEBUG` in YAML for per-page OCR steps and attachment preview details, or `WARNING` to reduce output. The default is `INFO`. Application logs do not include credentials, message bodies, email addresses, attachments, header values, or search queries. IMAP has its own log level.

```yaml
logging:
  level: INFO
```

### Debugging IMAP sync

Set `log_level: DEBUG` inside the existing `imap:` section of `config.yaml` and restart. `INFO` shows poll summaries; `WARNING` (the default) shows the failing folder, step, and exception type. `DEBUG` adds UID counts and ranges and the source locations for failures. Credentials, message contents, raw server replies, and IMAP wire traffic are not logged. Folder names and UIDs can appear in logs.

To run a single poll without starting the UI:

```sh
.venv/bin/python main.py --config config.yaml --sync-once
```

This uses the configured database, imports new messages, and applies normal local retention. It does not write to the IMAP server. An exit status of `1` indicates a connection or folder failure.

### TLS certificate verification

IMAP and SMTP verify certificates and hostnames by default, for both `ssl` and `starttls`. To bypass those checks for a specific service, set `ignore_ssl_errors: true` under `imap:` or `smtp:` in `config.yaml`, then restart. TLS is still required; this does not fall back to plaintext or suppress other connection errors. Use this only for a trusted test setup: without verification, an impersonating server can intercept credentials and mail. For regular use, install the server's issuing CA in Debian's trust store instead.

## Mail behavior

- **Mail view:** Click anywhere on a message row to open it in the reader; clicking the star only toggles it. Select **Show headers** in the reader to view all message headers as plain text, including repeated fields. Click **Folders**, **Labels**, or **Search folders** in the sidebar to collapse or expand each section; Mailbox remembers your choice in YAML. Use the **Stacked layout** icon at the right of the view header to put the message list above the reader. Drag the divider or focus it and use Up/Down in stacked mode, or Left/Right in side-by-side mode on wide windows. Mailbox remembers the layout and each split size separately. Use the **Compact message list** icon beside the layout switch to toggle tighter row spacing; this choice is also saved. Click **Star**, **Subject**, **From**, or **Date** to sort the list by that column. Click it again to reverse the order. The pager shows the current and total pages for the active view or search. The default is newest first, and your sort and layout preferences are saved to `ui` in YAML.
- **Incoming:** The app polls the latest 100 messages per configured IMAP folder by default. Click the **Sync now** icon at the bottom of the sidebar to poll immediately without waiting for the next scheduled check; the same limits apply. The circular gauge counts down to the next automatic poll and resets after each check. Hover over it to see the time remaining. Mailbox doesn't change messages on the server unless [IMAP read-status updates](#imap-read-status) are enabled. More than 100 arrivals between polls can leave older arrivals unfetched. Server-side deletion does not remove a downloaded message. Identical message payloads share one local record and local star, label, and read state across their folder memberships.
- **Retention:** The default is 100 unstarred received messages per folder, 1,000 unique unstarred received messages globally, and a separate limit of 100 unstarred outgoing messages in local Sent. Received mail is ranked by IMAP's `INTERNALDATE`; Sent mail is ranked by local send time. A per-folder eviction removes only that membership. Starred mail is exempt from automatic retention. Adding a label automatically stars the message. Removing a label doesn't remove the star, but you can unstar it manually.
- **Trash:** Deleting a message moves it out of all active views into local Trash. Trash expires after seven days by default; anything that expires while the app is closed is purged the next time it runs. Restoring brings back prior folder memberships and message state, recreating unconfigured folders locally as needed. If retention would drop a restored membership, the app stars the message and shows a notice.
- **Search:** Unquoted terms match word starts: `vac` finds `vacation`, and `from:ali subject:vac` combines prefixes with fields. Use quotes for exact words or phrases, such as `subject:"summer vacation"`. Prefix search does not match the middle of a word. Use `AND`, `OR`, and `NOT` (case-insensitive); `NOT` binds first, then `AND`, then `OR`. Spaces imply `AND`, so `vacation NOT hotel` excludes hotel results. Use parentheses to group alternatives: `(subject:vac OR subject:trip) AND NOT from:alerts`. Use quotes to search for the literal words `and`, `or`, or `not`. The same syntax works in saved searches. An incomplete Boolean query shows no matches until it is complete. PDF text is indexed in the background; pages without usable embedded text are OCRed using Russian and English. The YAML sets OCR page and file size limits. Saved search folders are live queries displayed under Labels. The new and edit search-folder editors float above the mailbox, so you can keep reading messages. Drag the title to move the editor or drag its bottom-right triangle to resize it. The message list previews your draft query automatically as you type. Nothing is saved until you click **Save**. Close the editor to return to the previous view. Select one and use **Edit or rename search** to change its name or query, or **Delete search folder** to remove it from YAML without deleting any messages. Incoming HTML uses a limited set of formatting tags, without remote images or active content.
- **Attachment search:** Unqualified searches include PDF text, plain-text attachments, and visible text from HTML attachments. HTML tags, attributes, and script and style contents are not indexed. Text attachments over 1 MiB are skipped, with a 4 MiB total text-attachment budget per message. The first launch after upgrading may take longer while Mailbox indexes existing attachments from the local database. No IMAP resync or repeat OCR is needed.
- **Threaded view:** Click **Group messages into threads** in the top-right toolbar. Each row represents the earliest matching message in a thread, but the Date column shows and sorts by the thread's latest message. Folder and search filters still determine which threads appear. A single-message thread opens in the regular message reader. Longer threads show related messages in chronological order, including available replies from other folders (Trash is separate). The latest message and any unread messages start expanded. Other messages start collapsed. Click a message header to expand or collapse it, or use the **Expand all** and **Collapse all** icons in the thread toolbar. Opening a message marks it as read, except in Trash. Use **Mark unread** to flag a message for later. Messages are linked by reply headers, not by subject, and Mailbox remembers the toggle.
- **Russian search:** Unquoted Russian words also match dictionary forms using `pymorphy3`: `письмо` can find `письмами`, including in indexed attachment text. Field filters still apply, and quoted terms and phrases are not expanded.
- **Attachment previews:** Click **Preview** to view a PDF, supported image (PNG, JPEG, GIF, WebP, BMP), plain text, HTML, or an `.xlsx` spreadsheet inline. HTML previews keep basic formatting but strip scripts, styles, links, images, and other active content. SVG is shown as source text. PDFs use the configured `ocr.max_pages` and `ocr.max_pdf_mb` limits. For `.xlsx`, select a worksheet to see a read-only table of its first 100 rows and 20 columns. Formulas display cached values when available; Mailbox does not calculate them, fetch external links, or show charts and workbook formatting. Workbook previews are limited to 8 MiB compressed and 32 MiB unpacked and do not add cells to search. You can still download the original file.
- **Saving attachments:** In the desktop app, click an attachment’s filename to open **Save As**. If Debian has no configured Downloads directory, the dialog starts in `~/Downloads` if it exists, otherwise in your home directory. Existing files are not overwritten; choose a new name if needed.
- **Outgoing:** Compose, reply, reply-all, and forward open in a floating window so you can keep browsing mail. Drag its title to move it or its bottom-right triangle to resize it. You can also focus the triangle and resize with the arrow keys. The message field grows with the window. Click **Cc** or **Bcc** beside **To** to show or hide each field. Hidden recipients are not sent to, but their addresses reappear if you reopen the field. Reply-all shows Cc when it is prefilled. Sending uses plain text and supports attachments. Forward includes original attachments. The app saves a local Sent copy after SMTP acceptance without appending to IMAP. There are no persistent drafts. The total attachment limit is 24 MiB per outgoing message; the SMTP server may impose a lower limit.

### Label colors

Use a YAML mapping of label names to quoted hex colors. The older list format (for example, `labels: [Work, Finance]`) still works and uses the default color. Restart the app after editing the file.

```yaml
labels:
  Work: '#2563EB'
  Finance: '#15803D'
  Personal: '#DB2777'
```

## Validation

```sh
.venv/bin/python -m unittest discover -s tests -v
npm --prefix ui run build
# Optional: apt-get install xvfb xauth
xvfb-run -a .venv/bin/python -m tests.desktop_smoke
```

The tests exercise SQLite persistence and FTS5 search, the CherryPy API, the native OCR tools (also requires the DejaVu Sans test font from `fonts-dejavu-core`), and the desktop workflow. IMAP and SMTP service tests use test doubles and do not need or use credentials for a live account.
