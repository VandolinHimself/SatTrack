# SatTrack release workflow

For every completed change to this project, bump the version and update
`CHANGELOG.md` in the same change set. Use one bump per completed request,
including its tests and follow-up fixes. Skip read-only investigations.

Run `python scripts/bump_version.py patch "Describe the change"` from the
repository root. Choose the highest applicable level.

- `patch` for fixes, documentation, tests and maintenance
- `minor` for backward-compatible features
- `major` for breaking changes

Use a short summary that explains what changed for users or maintainers.
Add further bullets or upgrade instructions to the new entry as needed.
Run `python scripts/bump_version.py --check` before finishing. Report the
new version and distinguish changes in the checkout from deployment.
