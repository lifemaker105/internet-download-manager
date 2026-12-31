# Spoolix Bridge for Chrome and Edge

Load this directory as an unpacked Manifest V3 extension. The browser launches
`com.spoolix.native_host` using Native Messaging. The host talks only to the desktop API
on `127.0.0.1:6801`. The extension has no pairing code, desktop secret or HTTP
fallback.

## Starting the bridge

Run `python main.py` for the desktop or `python main.py --headless` for the
daemon. Keep the chosen process running while using the extension.

New installations store the per-user secret at `~/.spoolix/ipc.token`. Both processes must
run as the same user. The native host only reads this file. Keep it private.

## Registering a host

1. In Chrome or Edge, enable developer mode on the extensions page, load this
   folder and copy the extension ID. Use only IDs of your installed builds.
2. Run the command below from the project root, replacing the example ID.
   Pass both IDs separated by a space if Chrome and Edge assigned different IDs.
   On Windows, install the project with `python -m pip install -e .` first to
   create `spoolix-native-host.exe`. Use `--native-host-path PATH` for a custom
   launcher. On Linux a checkout can also generate a local launcher.
3. Register the printed manifest path for your browser, then use **Settings → Check connection**.

```bash
python main.py --install-native-host abcdefghijklmnopabcdefghijklmnop
```

On Windows, set the default string value of the appropriate registry key to
the absolute path of the generated JSON file.

- Chrome uses `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.spoolix.native_host`.
- Edge uses `HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.spoolix.native_host`.

On Linux, copy `com.spoolix.native_host.json` into the browser's user configuration
directory under `NativeMessagingHosts/`, for example
`~/.config/google-chrome/NativeMessagingHosts/` or
`~/.config/microsoft-edge/NativeMessagingHosts/`.

## Capture and privacy

- Use **Download with Spoolix** on a link or media item, or the inline **+ Spoolix**
  button. The popup lists jobs and offers commands appropriate to their state.
- Automatic capture pauses matching browser downloads and cancels them only
  after Spoolix returns a job ID. Failure resumes the browser download. A failed
  handoff is never queued for a second, unexpected download.
- **Download Page Links** submits up to 100 detected links and media URLs.
  Page scans and stream detection run in the isolated content script.
- Cookie forwarding is off by default. To opt in, enter exact origins under
  **General** and approve the browser permission. Only explicit, individual
  downloads with a matching page and target origin can receive cookies.
  Automatic capture, batch requests and HLS playlists omit them.
  Cross-origin referrers are reduced to the origin. HTTPS to HTTP omits them.
- A missing host or stopped desktop API is reported in the popup. Check the
  registered launcher, the allowed extension ID and the running desktop API.

## Native messages

Each request is a UTF-8 JSON object framed by a four-byte little-endian length.
The host accepts `health`, `list_downloads`, `add_download` and `command`.
For example, `{"action":"add_download","payload":{"url":"https://example.org/file.zip"}}`
queues a file. For commands include `id` and `command` in the payload, plus
`new_url` and optional `headers` when refreshing an expired URL.
Replies contain `ok` and either `data` or `error`.
