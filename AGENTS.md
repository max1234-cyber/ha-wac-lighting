# Instructions for AI coding agents

Before changing this integration, read this file in full. Treat the established design decisions and user requirements below as project requirements, not suggestions. Do not silently reverse them during refactors. If a requested change appears to conflict with them, explain the conflict and ask before changing the architecture.

When working in a Home Assistant or Open Home Foundation repository, also follow the [Home Assistant AI policy](https://contributors.home-assistant.io/start/ai-policy/). The policy is maintained externally; refer to the current version rather than copying it into this repository.

## Working rules

- Work in this repository and make requested code changes directly when authorized.
- Keep changes narrowly scoped to the request. Do not opportunistically refactor unrelated code.
- Inspect the current implementation and tests before editing; do not rely on old summaries.
- Preserve user decisions documented here. Do not make the user repeat them.
- Add or update tests for behavioral changes. Run relevant tests and report exactly what was run and whether it passed. Never claim CI passed unless an actual workflow result confirms it.
- Do not claim code has been installed or tested on the user's Home Assistant instance unless that was actually done.
- Do not ask whether the user has backups before making routine repository changes.
- Prefer Home Assistant public APIs. Do not mutate immutable/read-only context views or rely on deprecated/private helpers.
- Keep API calls local to the WAC controller. Do not add cloud dependencies.
- Never put real or potentially personally identifiable or environment-specific values in source code or tests, including API request/response examples, fixtures, snapshots, logs, and documentation. Use clearly synthetic MAC addresses, IP addresses, device names, location IDs, firmware versions, and other values instead; do not copy values from a user's actual controller or network.

## Established design decisions

### Location and controller identity

- One Home Assistant config entry represents one WAC physical installation/location.
- The config entry's permanent unique ID is the WAC `locationId`.
- A location may contain multiple physical WAC controllers.
- Each physical controller is identified by its normalized `staMac` returned by the controller's `/device` endpoint.
- Do not use the mDNS service instance name as the permanent config-entry unique ID.
- Do not create one config entry per controller. Keep multiple controllers inside the location's single config entry.
- One logical Home Assistant location device represents the WAC installation; each physical controller is a child device.
- Location-wide WAC groups are represented once per location. Fixture entities belong to the controller that owns the fixture.

### Discovery and API-call behavior

- Zeroconf rediscovery must not query `/device` just to determine whether an already-configured controller has reappeared.
- WAC Zeroconf advertises the full controller MAC in `discovery_info.properties["MAC"]`. Normalize and use this MAC as the discovery flow unique ID before querying `/device`.
- Let Home Assistant's normal unique-ID handling suppress ignored discoveries and duplicate in-progress discovery flows. Do not infer controller identity from the mDNS instance-name suffix.
- After discovery confirmation, switch the flow unique ID to `locationId` only when creating a new location entry; keep the cached controller MAC as the physical-controller identity. Check for an existing/in-progress location flow before creating the entry.
- Manual setup may intentionally recover an ignored controller. Remove the matching `SOURCE_IGNORE` entry before proceeding so it cannot leave stale discovery suppression behind.
- Normalize stored controller MACs before comparing or updating them so formatting differences cannot create duplicate controller records.
- A new controller in an existing location must remain discoverable and addable. Do not abort merely because its location already has a config entry.
- After confirmation, use `/device` `staMac` for physical-controller identity and `locationId` to associate the controller with the correct location.
- Manual setup queries `/device` after the user submits the host and port.
- Cache the `/device` response during discovery confirmation so confirming does not make a second API request.

### Discovery title and form

- The Zeroconf discovery flow title must use the controller's `deviceName` from `/device`.
- Keep description placeholders for controller name and location name separate from the discovery title.
- Use Home Assistant's supported config-flow title-placeholder mechanism.

### Controller naming

- Prefer API `deviceName` as the suggested Home Assistant child-device name.
- Preserve user-assigned names in the Home Assistant device registry; do not overwrite a user's custom name during refresh/reload.

### Command and state behavior

- Publish optimistic fixture state to Home Assistant immediately when a fixture, group, or automation command is issued; do not wait for the controller's several-second response.
- Group commands and automation group actions must update the state of each affected underlying fixture so individual fixture entities and aggregate group entities stay consistent.
- If a successful command response omits fixture state, retain the optimistic state rather than issuing an immediate read.
- If a controller returns an error for a control command, schedule a state refresh for the affected fixtures five seconds after the response. Do not immediately poll as part of the command path.
- Conditional automations cannot be predicted from their definitions; reconcile their affected fixtures using the same five-second delayed refresh.
- Protect newer commands from stale delayed refreshes with per-fixture version checks.

## Before changing architecture

The following are deliberate choices: one config entry per location, multiple controllers per entry, location ID as config-entry unique ID, MAC as physical-controller identity, and controller device names initially sourced from `deviceName`. Do not replace these with per-controller config entries, mDNS-based config-entry IDs, or redundant registry structures without explicit user approval.

## Documentation maintenance

When the user makes a durable architecture decision, states a constraint that should govern future implementation, or corrects an agent's behavior, update this file in the same change when appropriate. Keep it concise and specific. Do not add transient debugging details, credentials, private network addresses, or sensitive personal information.
