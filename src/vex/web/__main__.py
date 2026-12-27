"""Run the T02 web dashboard server.

Single-vault configuration comes from the environment so no credentials are baked in:

- ``VEX_VAULT_ROOT``: path to the Git-backed vault working checkout.
- ``VEX_MEMBERSHIP_STATE``: scoped membership/grant state path.
- ``VEX_OPERATIONS_STATE``: scoped operation/recovery state path.
- ``VEX_GIT_REMOTE``: optional Git remote name for pushing the accepted branch.
- ``VEX_WEB_PORT``: listen port (default 8765).

Multi-vault deployment (G03) uses ``VEX_WEB_CONFIG``, a path to a JSON file:

    {
      "membership_state": "...",
      "operations_state": "...",
      "port": 8765,
      "grants": [{"subject": "github:<id>", "vault_id": "...", "role": "admin"}],
      "vaults": [{"vault_id": "...", "vault_root": "...", "remote": "origin",
                  "sign_commits": true}]
    }

Identity resolves through GitHub OAuth with the verified runtime token; the client
supplies the bearer token. Hosted data access and accepted writes belong to T01.
"""

from __future__ import annotations

import json
import os

from vex.hosted.auth import GitHubOAuthVerifier, MembershipStore
from vex.hosted.service import HostedVaultService
from vex.web.server import WebApp, default_github_transport, serve


def _verifier() -> GitHubOAuthVerifier:
    return GitHubOAuthVerifier(transport=default_github_transport)


def _single_app() -> WebApp:
    vault_root = os.environ["VEX_VAULT_ROOT"]
    membership = MembershipStore(os.environ.get("VEX_MEMBERSHIP_STATE", "membership.sqlite3"))
    service = HostedVaultService(
        vault_root=vault_root, membership=membership, verifier=_verifier(),
        state_path=os.environ.get("VEX_OPERATIONS_STATE", "operations.sqlite3"),
        remote=os.environ.get("VEX_GIT_REMOTE"),
    )
    return WebApp({service.vault.vault_id: service})


def _config_app() -> WebApp:
    with open(os.environ["VEX_WEB_CONFIG"], encoding="utf-8") as handle:
        config = json.load(handle)
    membership = MembershipStore(config["membership_state"])
    for grant in config.get("grants", []):
        membership.grant(grant["subject"], grant["vault_id"], grant["role"])
    services: dict[str, HostedVaultService] = {}
    for vault in config["vaults"]:
        service = HostedVaultService(
            vault_root=vault["vault_root"], membership=membership, verifier=_verifier(),
            state_path=config["operations_state"], remote=vault.get("remote"),
            sign_commits=vault.get("sign_commits", False),
        )
        services[service.vault.vault_id] = service
    return WebApp(services)


def build_app() -> WebApp:
    if os.environ.get("VEX_WEB_CONFIG"):
        return _config_app()
    return _single_app()


def main() -> None:
    if os.environ.get("VEX_WEB_CONFIG"):
        with open(os.environ["VEX_WEB_CONFIG"], encoding="utf-8") as handle:
            port = json.load(handle).get("port", 8765)
    else:
        port = int(os.environ.get("VEX_WEB_PORT", "8765"))
    host = os.environ.get("VEX_WEB_HOST", "127.0.0.1")
    server = serve(build_app(), host=host, port=port)
    print(f"Vex web dashboard listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()