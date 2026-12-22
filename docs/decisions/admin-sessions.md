# Use a single admin session for changes

**Context.** Visitors should be able to inspect public demo data without signing in. Resolving a group or requesting a sync changes shared state.

**Decision.** Keep reads public. Verify the admin login with Argon2id and issue a signed, expiring browser cookie. Require an admin session for protected writes. Check the origin and CSRF header for browser changes. Authenticate GitHub deliveries separately by signature.

**Alternatives considered.** GitHub OAuth with repository permissions could support teams. Giving every visitor write access would let unrelated visitors change the demo.

**Consequences.** There is no account provisioning. The design cannot distinguish individual operators or grant different roles. A signed-in admin does not make reads private. Private repositories need a read-access policy before onboarding.

[Security model](../security.md) · [Session implementation](../../backend/app/auth.py)
