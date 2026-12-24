# Every role against every action, measured

Produced by `python scripts/role_scenario_matrix.py`; do not edit by hand. Each cell is the
status code the API answered for that role performing that action as themselves, and every
refusal is checked against PostgreSQL: no row written, and an `auth.denied` row naming the
account and the capability it lacked.

| role | camera create | zone create | user create | alert sound | provider grant | violation read | export | audit read | retention read | camera list | zone list |
|---|---|---|---|---|---|---|---|---|---|---|---|
| platform_admin | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 |
| site_admin | 200 | 200 | 200 | 200 | 403 | 200 | 200 | 403 | 403 | 200 | 200 |
| hse_manager | 403 | 200 | 403 | 403 | 403 | 200 | 200 | 200 | 403 | 200 | 200 |
| hse_officer | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 | 403 |
| site_supervisor | 200 | 200 | 403 | 200 | 403 | 200 | 403 | 403 | 403 | 200 | 200 |
| viewer | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 200 | 403 |
| auditor | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 200 | 403 | 403 | 403 |
| portfolio_owner | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 | 403 |
| contractor_admin | 403 | 403 | 200 | 403 | 403 | 200 | 403 | 403 | 403 | 200 | 403 |
| contractor_user | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 403 | 403 |
| service_account | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 403 | 403 |

| measure | count |
|---|---|
| cells measured | 121 |
| roles | 11 |
| actions | 11 |
| allowed | 43 |
| refused | 78 |
| allowed cells that wrote their row | 14 |
| refused cells that wrote a row | 0 |

A refused cell that wrote a row, or an allowed cell that answered 2xx without its row or
without its audit row, fails the suite; the zeros above are read from the same run.
