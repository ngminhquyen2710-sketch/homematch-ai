# HomeMatch backend curl examples

Run in a POSIX backend shell. On Windows, use the downloadable Python example.
Obtain a finite sandbox and store its scoped key in the backend environment.
Set `HOMEMATCH_BASE` to the approved HTTPS application origin (no trailing slash),
and `HOMEMATCH_API_KEY` in your secret store. Never place the key in browser code,
query parameters, committed files or verbose HTTP logs.

These two calls require `usage:read` and `search:read`. Neither invokes paid AI.

```sh
curl --fail-with-body --retry 0 \
  -H "Authorization: Bearer $HOMEMATCH_API_KEY" \
  "$HOMEMATCH_BASE/api/public/v1/usage"

curl --fail-with-body --retry 0 \
  -H "Authorization: Bearer $HOMEMATCH_API_KEY" \
  -H 'Content-Type: application/json' \
  --data '{"criteria":{"hard":[{"field":"price","operator":"LTE","value":1100000000}]}}' \
  "$HOMEMATCH_BASE/api/public/v1/search"
```

For the complete upsert → explicit analysis → poll → usage journey, use
`pilot_client.py`. It reads current inventory and policy versions and requires
`--confirm-ai` to request sandbox AI. Preserve the exact payload/Idempotency-Key
for uncertain retries. Keep the accepted operation ID through restarts. A 429
requires waiting for `Retry-After`; do not automatically retry a changed write.
UNKNOWN is an uncertainty state, not permission to redo provider work.

The downloadable OpenAPI lists actual closed request fields and required scopes.
Import is bounded to 25 reviewed rows; use source/rights evidence and poll its
durable job. No media upload or remote fetch is part of this commercial API.
