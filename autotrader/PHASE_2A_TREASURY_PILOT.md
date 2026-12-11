# Treasury historical archive pilot for independent review

This candidate has retrieved official documentation only. Its fixed-object dates are documented source claims, pending independent authorization and payload validation. No market observations were downloaded.

## Exact proposed first pilot

One GET to https://home.treasury.gov/system/files/276/yield-curve-rates-1990-2000.csv, covering observation-date labels [1990-01-01, 2001-01-01). The code allows two additional independent objects, 2001–2010 and 2011–2020, requiring their own signed permits. First pilot permit: one request, max 4,096 rows, max 4 MiB, no redirects, retries or subrequests. Reject the combined 1990–2024 file, discovery from redirects, undocumented time ranges, and 2021–2023 until a server-bounded separate contract is reviewed. Treasury yields are rates in percent, not realized investment returns. As-of release times and revisions are unverified; archive results remain retrospective diagnostics. Date labels are encoded under a UTC date-label convention for authorization, not as publication timestamps. Monotonicity is not a guarantee of archive completeness. Raw bytes and atomic manifest are retained in the worker SQLite database outside Git; calendar and gap checks are required before downstream use.

Official evidence: [CSV archive](https://home.treasury.gov/interest-rates-data-csv-archive/), [Treasury curve methodology](https://home.treasury.gov/policy-issues/financing-the-government/interest-rate-statistics/treasury-yield-curve-methodology), and [17 USC §105](https://www.govinfo.gov/link/uscode/17/105) for US Government work. Review the Treasury-authored rates within this scope and attribute the Treasury. That statute does not confer rights for unrelated third-party content.

## Owner handoff after independent review

Select an isolated Linux host under an independent operator. Install the reviewed checkout and interpreter into root-owned read-only locations. Do not mount protected data, shared credential homes or broker access on the acquisition host. Keep the signing key off that host. Review the exact fixed object, bounds and allowed fields, record the official license evidence hash, and sign the canonical permit JSON using the independent Ed25519 key. Validate the resulting plan offline. Approval form:

- Registration: version 1, unique diagnostic dataset identity and registered family; its exact window matches the fixed archive. Use register_plan; preserve its digest.
- Permit: provider us_treasury, adapter treasury-fixed-csv-v1, endpoint the exact archive URL, venue US_TREASURY, product nominal_par_curve, instrument and vendor_symbol US_TREASURY_PAR_CURVE, fields ["published_nominal_par_curve_percent"], window exactly the archive, available_before null, purpose historical_retrospective_diagnostic, one request and independent issuer expiry. Preserve the exact license and registration digests.
- Plan envelope: {"authorization":{"permit":body,"signature":"hex Ed25519 signature"},"registration":registered_envelope}. Use Acquisition.encoded for canonical bytes. Do not copy signing keys into the package or runtime.

The following commands are provisioning commands for the independent host, and must only be run after approval. Set REVIEW_ROOT and PYTHON_BIN to the read-only install and TreasuryIP to an independently verified public IPv4 destination for home.treasury.gov. Treasury HTTPS pins the TLS hostname even while connecting to that IP. No DNS or proxy configuration is used by the worker. Fail closed on CDN changes; independently reverify the new destination.

    sudo useradd --system --no-create-home --shell /usr/sbin/nologin vibe-treasury
    sudo install -d -o vibe-treasury -g vibe-treasury -m 0700 /var/lib/vibe-treasury
    sudo install -d -o root -g root -m 0755 /etc/vibe-treasury
    id -u vibe-treasury

Install /etc/vibe-treasury-worker.json as root, mode 0644, with uid the numeric UID above, caller the independently approved caller, authority_public_hex the raw 32-byte public key in hex, approved_ipv4 the verified address and database /var/lib/vibe-treasury/ledger.sqlite. Install the approved signed plan at /etc/vibe-treasury/approved.json, root-owned, mode 0644. Keep the developer UID separate and deny it access to worker storage and privilege escalation. Apply a host-level policy denying direct outbound SDK/HTTP to the development runtime; for a local research job run it in its own network namespace (systemd PrivateNetwork=yes, or equivalent). Verify with a socket probe as the research UID and inspect the worker's restrictive cgroup/network policy before retrieving data. Do not accept a configuration if the host cannot enforce systemd IP filters. Place the ledger on a quota-limited mount, budget 64 MiB for the single pilot, and retain an independently hashed post-run copy. Run only the reviewed command under the worker UID:

    sudo systemd-run --unit=vibe-treasury-pilot --wait --pipe \
      --uid=vibe-treasury --gid=vibe-treasury \
      --working-directory="$REVIEW_ROOT" \
      --property=ProtectSystem=strict --property=ProtectHome=yes \
      --property=ReadWritePaths=/var/lib/vibe-treasury \
      --property=NoNewPrivileges=yes --property=PrivateTmp=yes \
      --property=RestrictAddressFamilies=AF_INET \
      --property=IPAddressDeny=any --property="IPAddressAllow=$TreasuryIP/32" \
      --property=RuntimeMaxSec=60 \
      /usr/bin/env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
      "$PYTHON_BIN" -m autotrader.acquisition_cli run-treasury --plan /etc/vibe-treasury/approved.json

The owner must verify actual egress denial and retain the independent approval. The current development workspace could not create a network namespace: both bwrap and unshare failed because UID mapping was read-only. Do not run production I/O here. The pinned transport enforces endpoint and no redirects for this worker; the OS boundary is required to prevent arbitrary developer scripts from bypassing it. In a failed attempt keep the reservation charged and seek a new separately approved permit if a retry is needed.
