# Chart.js (vendored)

- Version: 4.6.1 (npm `chart.js`, released 2026-10-22), file `dist/chart.umd.min.js`
- License: MIT (see `LICENSE.md`)
- Source: https://registry.npmjs.org/chart.js/-/chart.js-4.6.1.tgz, verified against the npm
  `dist.integrity` checksum
  `sha512-hJyniucsFmq//EvXYvJ6c6mahPoI3kaxdjVH8awTaJ/fDNWeSqqqArixMJWkWNN6fcYvPU3HneSANFNYtRi61g==`

Served locally (no CDN) because the dashboard's Content-Security-Policy only allows
scripts from this server. Chart.js 3+ injects no CSS and uses no `eval`, so it works under
`script-src 'self'; style-src 'self'`. Loaded only on pages that show charts.

To update: download the new tarball, check its integrity against
`https://registry.npmjs.org/chart.js`, and replace both files.
