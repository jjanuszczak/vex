"""Run the T02 web dashboard server.

Configuration comes from the environment so no credentials are baked in:

- ``VEX_VAULT_ROOT``: path to the Git-backed vault working checkout.
- ``VEX_MEMBERSHIP_STATE``: scoped membership/grant state path.
- ``VEX_OPERATIONS_STATE``: scoped operation/recovery state path.
- ``VEX_WEB_PORT``: listen port (default 8765).

Identity resolves through GitHub OAuth with the verified runtime token; the client
supplies the bearer token. Hosted data access and accepted writes belong to T01.
"""

from __future__ import annotations

import os

from vex.hosted.auth import GitHubOAuthVerifier, MembershipStore
from vex.hosted.service import HostedVaultService
from vex.web.server import WebApp, default_github_transport, serve


def build_app() -> WebApp:
    vault_root = os.environ["VEX_VAULT_ROOT"]
    membership = MembershipStore(os.environ.get("VEX_MEMBERSHIP_STATE", "membership.sqlite3"))
    verifier = GitHubOAuthVerifier(transport=default_github_transport)
    service = HostedVaultService(
        vault_root=vault_root,
        membership=membership,
        verifier=verifier,
        state_path=os.environ.get("VEX_OPERATIONS_STATE", "operations.sqlite3"),
        remote=os.environ.get("VEX_GIT_REMOTE"),
    )
    return WebApp({service.vault.vault_id: service})


def main() -> None:
    port = int(os.environ.get("VEX_WEB_PORT", "8765"))
    server = serve(build_app(), host=os.environ.get("VEX_WEB_HOST", "127.0.0.1"), port=port)
    print(f"Vex web dashboard listening on http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()