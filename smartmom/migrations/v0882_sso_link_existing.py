"""Single sign-on hardening: sso_provider.link_existing — linking a first-time external identity to an existing
local account with the same name is now opt-in (off for existing providers too)."""
TITLE = 'SSO: opt-in linking of existing accounts by name'


def up(op):
    op.add_column('sso_provider', 'link_existing', backfill=False)
