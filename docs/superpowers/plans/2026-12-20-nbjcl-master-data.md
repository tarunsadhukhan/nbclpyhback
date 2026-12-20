# Plan — NBJCL Master Data, legacy-faithful pass

Spec: `docs/superpowers/specs/2026-12-20-nbjcl-master-data-design.md` (decisions) +
`docs/superpowers/specs/nbjcl-master-data/spec_{A,B,C}.md` (legacy detail).
Legacy forms: `docs/superpowers/SmartEye-NBJCL/Smart_Eye/Source/SmartEyeMaster/SmartEyeMaster/`.

## Rules for every task
- Edit only the files of your group. Shared files — `src/hrms/nbjclmd/common.py`, `src/hrms/nbjclMasterData.py`,
  `_components/DocDialog.tsx`, `_components/docForms.ts`, `_components/DocPage.tsx` — are NOT edited by group agents;
  report any need instead (a new SCREENS entry function name is fine to report; the lead wires it).
- Sync handlers, `{"data": ...}`, bind params, no string joins across PayOSAL / PayOMiscRate / PayOWagesRate
  (unicode_ci) and the 0900 tables. Never alias a column `t`.
- Messages copied from legacy exactly (spec §2). `\r` in legacy messages → `\n` in the API detail.
- Writes only through the save endpoints; no DDL on nbjcl except Group B's remarks migration.
- Never commit. Never touch `.env`, `sqlserver.env`, `docs/superpowers/SmartEye-*`.
- Check: backend tests (rolled back) and `npx tsc --noEmit -p .` in /var/www/nbclnxtfront (filter to your files).

Test command (the `.env` lacks DATABASE_PORT; don't edit it):
```
cd /var/www/nbclpyhback && .venv/bin/python -c "
import os,sys
from dotenv import dotenv_values
e=dotenv_values('.env'); os.environ.update({k:e[k] for k in ('DATABASE_USER','DATABASE_PASSWORD','DATABASE_HOST')}); os.environ.update({'DATABASE_PORT':'3306','DATABASE_DEFAULT':'nbclmain'})
import pytest; sys.exit(pytest.main(['src/test/test_hrms_nbjcl_master_data.py','-q','-p','no:warnings']))"
```

## Group A — DA Rate Setup, DA Rate Update, Wages Rate Setup
Files: `src/hrms/nbjclmd/da.py`, `src/hrms/nbjclmd/wages.py`, FE `_components/screensRates.ts`,
new tests in `src/test/test_hrms_nbjcl_md_rates.py`.
Tasks: spec §2 DA Rate Setup, DA Rate Update (single-employee rewrite: key eff_date + employee, info fields, list
of all PayODARate rows), Wages Rate Setup.

## Group B — Staff Salary Setup, PTAX Rate Setup, Holiday Master
Files: `src/hrms/nbjclmd/staff.py`, `src/hrms/nbjclmd/ptax.py`, FE `_components/screensStaff.ts`,
`src/masters/holidayMaster.py` (or wherever the holiday API lives), the hrmsmasters/holdidayMasters page files,
migration `dbqueries/migrations/holiday_master_remarks.sql` (+ ORM if a model exists),
tests `src/test/test_hrms_nbjcl_md_staff.py`.
Migration: write it; apply to nbjcl only (lead applies elsewhere after review).

## Group C — Work Type Master, Work Type Allocation, Dept. Voucher Rate, Emp. Voucher Rate
Files: `src/hrms/nbjclmd/worktype.py`, `src/hrms/nbjclmd/voucher.py`, FE `_components/screensVoucher.ts`,
tests `src/test/test_hrms_nbjcl_md_voucher.py`.

## After the groups
1. Lead wires reported shared needs. 2. Review agent per group vs the legacy .cs. 3. Full tests + tsc.
4. Memory + report deviations to the user.
