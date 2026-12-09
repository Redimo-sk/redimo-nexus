# Provider limits

The Studio owner overview, agent readiness view and existing terminal status view use the shared control. See [the Studio integration and v3 contract](STUDIO.sk.md) for standalone embedding, independent provider updates and complete snapshot replacement. V1 and v2 remain supported.

Confirmed subscribers appear once per issuer, registration account and subscription ID. Expand the agent list for explicitly attributed usage. Matching registration labels or equal percentages do not authorize grouping. See [subscription membership](SUBSCRIPTIONS.sk.md).

The compact renderer accepts strict v1 snapshots and the optional v2 service context. See the [compact interface](COMPACT.sk.md), [v2 schema](../../foundation/provider-limits-v2.schema.json) and [synthetic example](provider-limits-v2.example.json). V2 adds explicit connection state, optional plan and measured facts, separate reset grants with independent expiries, model labels and reset-only windows. Only evidenced fields are rendered. Use the optional subscribe(update) callback for complete authorized snapshots as plans change. Return an unsubscribe callback for cleanup. The clock only ages existing evidence. The reset badge is not an action and cannot consume a grant. Hover, focus or tap a time or the reset badge for precise dates. The shared card accepts a complete, authorized JSON snapshot. Only the producer reads provider data, confirms the exact connection and service, establishes freshness and refreshes the snapshot. There is no authentication, storage, network client, provider dispatch logic or default provider quota in the module.

Link `provider-limits.css` beside the Studio styles. Serve the three provider-limits JavaScript modules as ordinary ES modules from the same directory.

```js
import { mountProviderLimits } from './provider-limits.js';
const limits = mountProviderLimits(container, {version: 1, services: []});
// In the host's subscription callback, after checking the active instance, owner,
// connection generation and request ordering, replace the entire snapshot.
limits.update(authorizedSnapshot);
// On read failure publish explicit unavailable rows or use update(null) to clear the view.
// On sign-out, route exit, owner switch or teardown:
limits.destroy();
```

See the [Slovak contract](CONTRACT.sk.md), [machine-readable schema](../../foundation/provider-limits-v1.schema.json) and [fixture](provider-limits-v1.example.json). Examples use invented accounts and values. The named durations and units do not claim that a real plan provides those windows. The example clock is 2030-01-15T10:01:00Z. Never override the clock in production. Once all evidence expires, the compact view shows its empty state.

Use a stable opaque local connection ID and service ID. The composite key also includes provider ID and access mode. Give each window or distinct metric its own stable ID. A service with no published numeric policy is distinct from an unknown, unavailable or stale observation. A documented source reporting exhaustion without a number uses `exhausted`. Report a separate unavailable service or window even if another service on the same connection is measurable. Never cast null, a missing field or an ambiguous profile to zero. A UTC offset, a measurement timestamp and an exclusive validity deadline are required for every affirmative observation. Optional reset times can shorten validity. The widget schedules local expiry only. It never refreshes data.

Shared pools need an evidence reference and an explicit authorized member list of full service keys. The widget validates membership and never propagates observations between connections. The host enforces authorization before construction. Numeric values are finite and nonnegative within the safe-number range, with `used` or `remaining` direction. A percent is a 0–100 value. Optional totals use the same unit. Credits never imply currency. Supply a documented currency code if an amount really is monetary. Do not send a rounded value if the conversion would turn a positive amount into zero. Publish unknown when the original amount cannot be represented faithfully.

The renderer reuses the Studio palette via its published CSS variables. The disclosure uses native HTML keyboard behavior. The component supports Slovak, Czech and English, uses the document language by default, formats dates in the viewer's time zone, preserves focus on refresh and accepts an explicit locale. Integrators should mount it in their existing owner view once authorized v1 sources are available. No existing readiness endpoint is silently reinterpreted. The readiness backend already joins windows by connection. Its display projection, provider-level manager lookup, source-specific fields, timestamps and nonnumeric policy require explicit verified mapping by each producer. The UI is observational and does not change readiness or routing.

The v1 envelope rejects unknown fields, future schema versions, duplicate service/window keys, malformed times and invalid scopes. An invalid replacement clears previous numbers and returns false; valid replacements return true. A single card may be mounted by passing one service. A broken producer can be isolated by validating each provider payload before composing the authorized overview. See `tools/test_provider_limits.mjs` and `tools/check_provider_limits_ui.cjs` for runnable examples.
