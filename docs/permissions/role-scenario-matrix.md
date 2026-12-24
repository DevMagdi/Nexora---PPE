# Role scenario matrix (API + PostgreSQL), 11 roles x 10 actions

| role | camera create | zone create | user create | alert sound | provider grant | violation read | export | audit read | retention read | camera list |
|---|---|---|---|---|---|---|---|---|---|---|
| platform_admin | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 |
| site_admin | 200 | 200 | 200 | 200 | 403 | 200 | 200 | 403 | 403 | 200 |
| hse_manager | 403 | 200 | 403 | 403 | 403 | 200 | 200 | 200 | 403 | 200 |
| hse_officer | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 |
| site_supervisor | 200 | 200 | 403 | 200 | 403 | 200 | 403 | 403 | 403 | 200 |
| viewer | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 200 |
| auditor | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 200 | 403 | 200 |
| portfolio_owner | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 |
| contractor_admin | 403 | 403 | 200 | 403 | 403 | 200 | 403 | 403 | 403 | 200 |
| contractor_user | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 |
| service_account | 403 | 403 | 403 | 403 | 403 | 200 | 403 | 403 | 403 | 200 |

| role | allowed | refused | rows written on allowed | refused-but-wrote |
|---|---|---|---|---|
| platform_admin | 10 | 0 | 5 | 0 |
| site_admin | 7 | 3 | 4 | 0 |
| hse_manager | 5 | 5 | 1 | 0 |
| hse_officer | 2 | 8 | 0 | 0 |
| site_supervisor | 5 | 5 | 3 | 0 |
| viewer | 1 | 9 | 0 | 0 |
| auditor | 3 | 7 | 0 | 0 |
| portfolio_owner | 2 | 8 | 0 | 0 |
| contractor_admin | 3 | 7 | 1 | 0 |
| contractor_user | 2 | 8 | 0 | 0 |
| service_account | 2 | 8 | 0 | 0 |
