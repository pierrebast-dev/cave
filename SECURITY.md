# Security policy

## Supported versions

Only the latest commit on `master` receives security fixes.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Use GitHub's private reporting instead: open the repository's **Security** tab
and click **Report a vulnerability**. Include:

- what an attacker can do, and under which setup (Docker, local dev, token set or not);
- the steps or a request to reproduce it;
- the commit you tested.

You should get an answer within 7 days. Once a fix is ready, the advisory is
published and you are credited, unless you ask not to be.

If the problem also exists in the upstream project
([khashashin/ogi](https://github.com/khashashin/ogi)), please report it there too.

## Security model

Cave is a **single-user application that runs on your own machine**. Read this
before you deploy it anywhere else.

- **There is no login.** Anyone who can reach the backend API can read and change
  every investigation and use the stored API keys through transforms.
- `docker-compose.yml` binds both ports to `127.0.0.1` only. Keep it that way, or
  set `OGI_API_TOKEN` to a long random value before you expose the API on a network.
  Put a TLS reverse proxy in front of it if traffic leaves your machine.
- Transforms send requests to public services and to URLs found in your data. The
  AI Investigator reads web content, and that content can try to steer it (prompt
  injection). Keep "approval before graph changes" on for untrusted targets.
- API keys for transforms and LLM providers are encrypted at rest with a Fernet key
  (`OGI_API_KEY_ENCRYPTION_KEY`, or an auto-generated `.ogi_secret_key` next to the
  database). Anyone who has both the database and that key file can decrypt them.
- Your data stays in your deployment. Cave sends no telemetry.

Reports that only apply when the API is deliberately exposed without a token are
still welcome, but they are treated as hardening, not as vulnerabilities.
