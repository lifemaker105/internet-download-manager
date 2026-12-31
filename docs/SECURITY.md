# Spoolix security

The local API binds to IPv4 loopback. It validates the Host and Origin headers.
Only the readiness endpoint is public. All download routes and the event stream
require a per-install Bearer token. Keep the token private. Windows protects it
with user-scoped DPAPI. POSIX installations use a user-only file.

The Native Messaging manifest allows only the extension IDs supplied at setup.
The host reads the token locally. The extension does not need it. Grant cookie
access only to trusted origins and review the
[extension's capture rules](../extension/README.md#capture-and-privacy).

Persisted request headers are encrypted with Fernet. An existing key or token
in the previous per-user data directory remains in use. Install the optional
`.[keyring]` extra if your installation relies on an OS keyring. The local
fallback key is stored under the user's credentials directory. A process running
as that user can read local secrets. Protect the database and backups too,
because download URLs may contain signed parameters.

Report security issues privately to the maintainers. Redact URLs, cookies,
tokens and other secrets from logs and screenshots.
