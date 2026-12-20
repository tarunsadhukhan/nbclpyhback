# SmartEye (Winsome) — Decompilation Extract

Recovered from the compiled .NET assemblies in `bin\Debug` (no source project
was present). The app is **VB.NET (WinForms)**. This package is an **IL-level
extract**, not reconstructed C#/VB source — it contains the full IL, every
embedded string/SQL statement, the table list, and a class/method map.

## 1. Database connection (recovered)

Stored in `bin\Debug\DBOle.Ole` as base64 fields separated by `:` and decoded
at runtime by `Connectivity.GetLoginInfo` → `Connectivity.SetCon`, which builds:

    Initial Catalog=<db>;Data Source=<server>;User Id=<user>;Password=<pass>; Trusted_connection=false

**Primary SQL Server (live):**

| Field    | Value |
|----------|-------|
| Server   | `3.109.237.102\sipldb,7070` |
| User     | `erp` |
| Password | `ERP#SFactor` |
| Database | `Smart_Eye_Jute_Purnasar_Winsome` (from `DBLike.Ole` / `DBOleORG.Ole`) |

    Server=3.109.237.102\sipldb,7070;Database=Smart_Eye_Jute_Purnasar_Winsome;User Id=erp;Password=ERP#SFactor;

**Second, HARDCODED Oracle credential** (baked into `AttnExportMREL.dll`, the
attendance-export module — not in any config file):

    Data Source=(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=192.168.10.173)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=ORCL)));User Id=MREL;Password=mrel2001eupho5954;

Other providers referenced: `Microsoft.ACE.OLEDB.12.0` and
`Microsoft.Jet.OLEDB.4.0` (Excel import/export).

## 2. Schema style

Tables follow **SAP Business One-style naming** (O-prefixed object tables,
`USR*` user/permission tables): `OADM, OUSR, USR1, USR4, OMNU, OCP, ODPT,
OEMPCD, OATTNTRF, OGP*, OPLD, OUQP, GRDS`, plus SQL views `dbo.*List`,
`dbo.WagesRate`, `dbo.DARate`, etc. See `tables.txt` (heuristic — includes some
false positives that are SQL keywords).

## 3. What's in this package

| Path | Contents |
|------|----------|
| `sql/sql_<assembly>.txt` | Every embedded SQL statement (2,882 total), reassembled from wrapped IL literals, separated by dashed lines |
| `strings/strings_<assembly>.txt` | All string constants (17,616 total) — messages, formats, connection fragments |
| `structure/<assembly>.txt` | Class + full method-signature map (see counts below) |
| `tables.txt` | Distinct table/view names referenced |
| `il/SmartEye-IL-full.zip` | Complete IL disassembly of all 7 assemblies (`ikdasm`) |

### Assembly map

| Assembly | Classes | Methods | Role |
|----------|--------:|--------:|------|
| SmartEyeMaster.dll   | 280 | 32,371 | Core: masters, connectivity, payroll/wages, most forms |
| SmartEyeHRMSJute.dll |  92 | 10,445 | HRMS / jute-mill specific |
| SmartEyeProduction.dll | 57 | 5,508 | Production module |
| Smart_Eye.exe        |  29 |  1,319 | Entry point / shell |
| QueryManager.dll     |  20 |    489 | Ad-hoc query builder + `Connectivity` DB helper |
| AttnExportMREL.dll   |  16 |    350 | Attendance export (holds the Oracle credential) |
| Update.exe           |  10 |     62 | Auto-updater |

## 4. Security notes (your deployment)

- Both DB passwords are recoverable: the SQL Server one is only base64 (trivially
  reversible), the Oracle one is plaintext in the DLL. Anyone with the app folder
  or DLL has them.
- If `3.109.237.102` (AWS Mumbai) exposes port 7070 to the internet, rotate the
  `erp` password and firewall the port. Same for the Oracle host if reachable.

## 5. Getting full readable VB/C# source

This container can't reach the decompiler tooling (NuGet / Microsoft CDN /
GitHub releases are blocked). To get a complete browsable source tree, run on a
machine with internet:

    dotnet tool install -g ilspycmd
    ilspycmd -p -o src_SmartEyeMaster   SmartEyeMaster.dll
    ilspycmd -p -o src_SmartEyeHRMSJute SmartEyeHRMSJute.dll
    ilspycmd -p -o src_SmartEyeProduction SmartEyeProduction.dll
    ilspycmd -p -o src_QueryManager     QueryManager.dll
    ilspycmd -p -o src_AttnExportMREL   AttnExportMREL.dll
    ilspycmd -p -o src_Smart_Eye        Smart_Eye.exe

(or open each DLL in ILSpy / dnSpyEx and File → Save Code.)
