# Security

Report sensitive issues privately through [GitHub security advisories](https://github.com/thuygom/digest/security/advisories/new). Do not post credentials, private reports or exploitable secrets in public issues.

This service is intended for one trusted owner, not mutually untrusted tenants. Its service token permits access to every account partition. Keep the default localhost binding, use HTTPS for remote access, and protect the host, database, output volumes and secret files. HTML publication is opt-in and unauthenticated; published claims and quotations become public.

The repository excludes `.env`, `.secrets`, private keys, generated reports and original deployment history. `.env.example` contains nonsecret defaults. The Docker build context uses an allowlist. Supply your own keys at runtime; never bake them into images or paste them into issues. Rotate any credential that was accidentally exposed, even after deleting it from Git.

Website collection rejects private/reserved IPs and credential-bearing URLs, rechecks redirects, pins HTTP requests to validated addresses, spaces requests per origin and stops requesting an origin after HTTP 403, 429 or 503. A robots.txt check is implemented, but the collection paths currently call the fetcher with it off; see the README's data governance section. Browser requests pass through that fetcher. Collection, PDF parsing and request sizes have limits. These controls reduce exposure but do not make arbitrary remote content trustworthy. Keep Python packages and Chromium current; run on a host without unrelated sensitive mounts.

Model output and quotations remain subject to human review. Quote presence, numeric fidelity and publication thresholds cannot establish the truth of every claim. API JSON contains internal paths and identifiers and should not be published wholesale.
