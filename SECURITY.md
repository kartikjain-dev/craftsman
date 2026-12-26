# Security policy

## Report a problem

Do not put exploit details, credentials, private code or personal data in a public issue or discussion.

1. Open the repository's [Security tab](https://github.com/kartikjain-dev/craftsman/security). If it shows
   **Report a vulnerability**, use that. Only the maintainers can read it.
2. If it doesn't, private reporting is off. Open an [issue](https://github.com/kartikjain-dev/craftsman/issues/new)
   that only asks for a private contact, and leave the details out.

Say which version you use (`claude plugin list` shows it), your system, and what an attacker could do. There is no
promised response time.

## Supported versions

Only the latest release gets fixes. The `Security` entries in the [changelog](CHANGELOG.md) say what each version fixed.

## What the guards do and don't do

Craftsman's hooks catch common mistakes. They are not a sandbox, and
[Safety and permissions](docs/safety.md) lists what they miss. A documented limit is not a vulnerability, but a
report that one of them is worse than described is welcome.
