# Security Policy

RISE is a **public** repository. Please do **not** report vulnerabilities through public issues, discussions, or pull requests.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting: repo **Security** tab → **Report a vulnerability** (this creates a private advisory visible only to maintainers and you).

Please include:
- Affected component or URL
- Steps to reproduce
- Potential impact
- Suggested fix, if any

We aim to acknowledge reports within 7 days. Reporters who wish to be credited will be credited in the advisory.

## Standing rules

- **Never commit secrets, credentials, API keys, or personal data.** This repo is public and git history is effectively permanent.
- `.env` files are gitignored; use `.env.example` (without real values) to document required configuration.
- Once RISE handles real citizen reports, that data (photos, identities, locations) is sensitive personal data under the Philippine **Data Privacy Act of 2012 (RA 10173)**. Vulnerability reports involving such data are treated as highest priority.
