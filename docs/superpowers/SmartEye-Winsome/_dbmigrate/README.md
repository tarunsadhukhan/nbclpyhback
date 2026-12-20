# SQL Server migration: 3.109.237.102,7070 -> localhost,1433

Method: SqlPackage BACPAC (schema + data), with automatic package repair.

## Launchers (double-click, one at a time)

| File | Database |
|---|---|
| `RUN-MIGRATION.bat` | Smart_Eye_Jute_Purnasar_Winsome_Live (full run) |
| `RUN-RESUME-IMPORT.bat` | Smart_Eye_Jute_Purnasar_Winsome_Live (reuse existing .bacpac) |
| `MIGRATE-1-S_Factor_Northbrook_Live.bat` | S_Factor_Northbrook_Live (~1.8 GB) |
| `MIGRATE-2-S_Factor_PunrasarSpecialities_Live.bat` | S_Factor_PunrasarSpecialities_Live (~75 MB) |
| `MIGRATE-3-Smart_Eye_Jute_Northbrook_Live.bat` | Smart_Eye_Jute_Northbrook_Live (~7.3 GB) |
| `VERIFY-1..3-*.bat`, `RUN-VERIFY.bat` | read-only source vs target comparison |

**Run one at a time.** They compete for disk, network and the SQL Server.
Leave the console window open; minimise it rather than closing it.

Or from a prompt:

```powershell
cd E:\sme\SmartEye-Winsome\_dbmigrate
powershell -ExecutionPolicy Bypass -File .\02-migrate.ps1 -Database "S_Factor_Northbrook_Live"
powershell -ExecutionPolicy Bypass -File .\03-verify.ps1  -Database "S_Factor_Northbrook_Live"
```

Switches: `-ExportOnly` (stop after export, nothing local touched), `-SkipExport` (reuse the .bacpac).

## What each run does

0.  Pre-flight: connects to both servers, reports size and free disk.
0b. **Self-test** - proves SqlPackage actually receives its arguments, aborts if not.
1.  Export a BACPAC. **If this fails the run stops before anything local is dropped.**
1b. **Repair** - BACPAC cannot carry server logins, so DACFx marks login-bound users
    "undeployable" and the import dies with SQL74502. This step strips those users,
    their role memberships and CONNECT grants, then recomputes the SHA-256 in
    `Origin.xml` so the package checksum stays valid. Skipped when not needed.
2.  DROP the local database.
2b. CREATE the server logins those users needed (source password for the `erp`
    login, a generated one otherwise - printed in the log).
3.  Import: tables, columns, defaults, constraints, indexes, views, procedures,
    functions, triggers, user types, schemas and all data.
4.  Post-import: compatibility level matched to source, recovery SIMPLE, the
    stripped users recreated as `db_owner`, orphaned users remapped, identity
    columns reseeded from actual data, statistics updated.

## Not carried by BACPAC

- SQL Agent jobs, linked servers, server-level configuration
- Filegroup / physical file layout (target uses defaults)
- Backup history, DB mail, CDC/change-tracking metadata

## Files

- `config.local.ps1` - credentials, gitignored. **Delete when done.**
- `logs\migrate-<db>-<timestamp>.log` - full transcript per run
- `out\<db>.bacpac`, `out\<db>.repaired.bacpac` - packages (large; delete when done)
- `out\verify-<db>-*.csv` - verification output
