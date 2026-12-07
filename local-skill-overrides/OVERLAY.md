# Local Skill Overlay

This directory contains local-only compatibility and private capability files used by
`local_skill_release.py`. The contents are intentionally ignored by Git and must be
packaged separately as a private overlay artifact. The release manifest records each
overlay file hash and an aggregate overlay fingerprint.

Do not place customer raw data, credentials, tokens or unredacted personal data here.
