# mariadb-cloud-demos

Public demos showcasing MariaDB Cloud technologies, workflows, and developer integrations.

Each demo lives in its own top-level directory with its own setup instructions and required dependencies. The repository is intentionally lightweight: clone it, choose the demo you want to explore, and follow that demo's README.

## Demo Catalog

| Demo | What it shows | Stack |
| --- | --- | --- |
| [`mariadb-exa-tpch`](mariadb-exa-tpch/README.md) | An HTAP demo on one MariaDB Cloud service with MariaDB Exa: TPC-H query times on MariaDB and through the smart router, a check that the results match, and how long a write takes to become visible in Exa. | Python, shell scripts, `mariadb` CLI, TPC-H |

## How To Use This Repo

1. Clone the repository:

```bash
git clone https://github.com/mariadb-corporation/mariadb-cloud-demos.git
cd mariadb-cloud-demos
```

2. Pick a demo directory.
3. Follow the README inside that demo for prerequisites, connection settings, and run commands.

## Repo Conventions

- Each demo keeps its own dependencies and setup steps local to its directory.
- Example config files may be committed as `.example` files (for example `exa.cnf.example`).
- Real credentials, config files with passwords, and service-specific secrets should never be committed.
- Demos are intended to be easy to inspect, run, and adapt rather than packaged as one shared product.

## Quick Links

- MariaDB Cloud portal: [cloud.mariadb.com](https://cloud.mariadb.com)
- MariaDB Cloud API keys: [cloud.mariadb.com/account-settings/api-keys](https://cloud.mariadb.com/account-settings/api-keys)
- MariaDB Cloud pricing and tiers: [mariadb.com/pricing/cloud](https://mariadb.com/pricing/cloud/)
- Issues and feedback: [mariadb-corporation/mariadb-cloud-demos/issues](https://github.com/mariadb-corporation/mariadb-cloud-demos/issues)
