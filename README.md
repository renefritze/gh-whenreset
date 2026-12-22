# gh-whenreset

A GitHub CLI extension that prints local reset times for matching rate-limit buckets.
Repository: https://github.com/renefritze/gh-whenreset

## Behavior

- Input source:
  - If stdin is piped, reads `gh api /rate_limit` JSON from stdin.
  - If stdin is interactive or empty (for example in cron jobs), runs `gh api /rate_limit` automatically.
- Default filter: only not-full buckets are considered (`remaining < limit`).
- `--all`: consider all buckets instead.
- `--tz IANA_NAME`: override output timezone (for example `UTC` or `America/New_York`).
- `--json`: print matching buckets as a JSON array instead of text (`[]` if none match).
- `--wait BUCKET`: print no table, sleep until that bucket resets, then exit `0`. Returns immediately if the bucket is full or its reset time has passed. A partly used bucket is waited for too. Cannot be combined with `--all` or `--json`.

Text output format (one line per matching bucket, sorted by reset time):

- `<local-time>  <bucket-name>  <relative-time>`
- `<local-time>` is `HH:MM` by default, and becomes `YYYY-MM-DD HH:MM` only when reset time is on a later local day.
- Example relative time: `in 10min`
- If a bucket is not exceeded (`remaining > 0`) and has a valid `limit`, the relative field includes `(<percent>% remaining)`.

Exit status:

- `0`: at least one bucket matched, or `--wait` finished.
- `1`: something went wrong (bad option, timezone, bucket or input, or `gh api` failed).
- `2`: no bucket matched; by default this means all rate limits are full.
- `130`: `--wait` was interrupted with Ctrl-C.

Messages for `1` and `2` go to stderr.

## Requirements

- [GitHub CLI](https://cli.github.com/)
- Python 3.13 or newer, available as `python3`

## Install

From a local clone:

```bash
gh extension install .
```

From GitHub:

```bash
gh extension install renefritze/gh-whenreset
```

## Usage

Default (auto-fetch from GitHub API):

```bash
gh whenreset
```

Consider all buckets:

```bash
gh whenreset --all
```

Force timezone:

```bash
gh whenreset --tz UTC
```

Get machine-readable output:

```bash
gh whenreset --json
```

```json
[
  {
    "name": "graphql",
    "limit": 5000,
    "remaining": 0,
    "reset": 1700000300,
    "reset_at": "2023-11-14T22:18:20+00:00",
    "seconds_until_reset": 600
  }
]
```

Run a command once the GraphQL limit has reset:

```bash
gh whenreset --wait graphql && ./my-script
```

Use pre-fetched JSON from stdin:

```bash
gh api /rate_limit | gh whenreset
```

## License

[MIT](LICENSE)
