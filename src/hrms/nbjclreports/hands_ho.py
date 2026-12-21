"""NBJCL Reports > Attendance Register > Hands Summary Report HO — the head-office workbook
"Hands Summary Report HO.xlsx" (docs/, North Brook), sheets sum / det / ocp, in its own layout:

  sum  hands per report row x category column x Duty / VCH (OT counts in Duty; the workbook's OT
       column is left out). Rows = the workbook's department rows
       (01 & 02 together, the finishing & sewing departments totalled on one row and listed below it,
       the godowns in their own section); columns = its 12 category groups (01-Permanent ... 15-LPF,
       12 + 13 together, outsider). Total-Hnds = Duty + VCH, Hnds/M.T. = Total-Hnds / weaving production;
       below: the production, staff and godown figures typed on the page and the totals the workbook
       computes from them, then the total hours (hands x 8).
  det  every attendance row of the date, legacy AttendanceReport columns.
  ocp  per department, hands per occupation x category, as =hours/8.

Hands = (working - idle hours) / 8 of the approved attendance of the date (daily_attendance); work type
Duty = attendance types R and O, VCH = anything else (C = voucher). A worked department that is on no
row of the workbook gets a row of its own above Total Mill Hands, so no hands are lost; a category that
fits no column gets a column of its own. The typed figures are saved per branch and date
(hands_summary_ho_input) like the Winsome report (src/hrms/winsomereports/hands_ho.py, which also
provides the det / ocp sheets).
"""
import base64
import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy.sql import text

from src.hrms.winsomereports.hands_ho import (BOLD, CENTER, N, WORK_TYPES, XLSX, _box, _company, _f, _sheet_det,
                                              _sheet_ocp, _wt, load_inputs, save_inputs)

# (column heading, category code prefixes); "outsider" takes OUTSIDER / CONTRACTOR
CATEGORY_COLS = (("01-Permanent", ("01",)), ("02-Special", ("02",)), ("03-Casual", ("03",)),
                 ("07 - T-1 DAY PF", ("07",)), ("08 - PF FROM DEC-11 NEW", ("08",)),
                 ("09 - EX-T (P.F.) OLD", ("09",)), ("14 - EXT NEW PF 2017", ("14",)),
                 ("05 - RETIRE BADLI", ("05",)), ("04 - EXT NPF VOUCHER", ("04",)),
                 ("12-NPF+13-LEARNER", ("12", "13")), ("15 - LPF", ("15",)), ("outsider", ()))
# (row label, department codes)
MILL_ROWS = (("01&02-jute,Batching", ("01", "02")), ("03-Preparing", ("03",)), ("04-Spinning", ("04",)),
             ("05-Winding", ("05",)), ("13-Mill Mechanic", ("13",)), ("07-Beaming", ("07",)),
             ("10 - Hand Sewing", ("10",)), ("30-Sacking Weaving", ("30",)), ("32-Hessian Weaving", ("32",)),
             ("14-Factory Mechanic", ("14",)), ("16-Workshop", ("16",)), ("17-Electric", ("17",)),
             ("TOT-FINISHING & SEWING (11,12,80,91,93)", None),  # = the FIN_ROWS
             ("46 - S-4 WEAVING", ("46",)), ("SQC MAZDOOR", ("49",)), ("TIME KEEPER", ()))
FIN_ROWS = (("11-Sewing", ("11",)), ("12-Finishing", ("12",)), ("80 - SEWING NIGHT", ("80",)),
            ("91 - BRANDING", ("91",)), ("92- BALE LOADING/UNLOADING", ("92",)), ("93 - PRESS & PACKING", ("93",)))
GODOWN_ROWS = (("81 - GODOWN - 6 BATCHING", ("81",)), ("85 - GODOWN - 8 BATCHING", ("85",)),
               ("82 - GODOWN - 6 SPINNING", ("82",)), ("86 - GODOWN - 8 SPINNING", ("86",)),
               ("83 - GODOWN - 6 WINDING", ("83",)), ("87 - GODOWN - 8 WINDING", ("87",)),
               ("88 - GODOWN - 5 CHAINA LOOM", ("88",)), ("89 - GODOWN - 3 SEWING", ("89",)))

PRODUCTION = (("loom_run", "Loom Run"), ("weaving_prod", "Weaving Production (M.T.)"),
              ("gdn5_prod", "5 No. Gdn. Production (M.T.)"), ("spg_warp", "Spinning Prod: WARP"),
              ("spg_weft", "Spinning Prod: WEFT"))
STAFF = (("staff", "Staff"), ("clerk", "Clerk"), ("watch_ward", "Watch & Ward"), ("others_staff", "Others Staff"),
         ("security_vch", "Security Vch"), ("contract_hands", "Contra. Mill Hands"))
GODOWN_HANDS = (("gdn3_hands", "3 No. Gdn Hnds"), ("gdn5_hands", "5 No. Gdn Hnds"),
                ("gdn6_hands", "6 No. Gdn Hnds"), ("gdn8_hands", "8 No. Gdn Hnds"))
INPUTS = [{"name": n, "label": label} for n, label in PRODUCTION + STAFF + GODOWN_HANDS]
NAMES = [i["name"] for i in INPUTS]
FIN_LABEL = MILL_ROWS[12][0]


def col_of(egroup: str) -> str:
    """Workbook column of an employee category ('07 - T-1 DAY PF' -> '07 - T-1 DAY PF', '13 - LEARNER' ->
    '12-NPF+13-LEARNER', OUTSIDER / CONTRACTOR -> 'outsider'); any other category is its own column."""
    g = (egroup or "").strip().upper()
    for head, codes in CATEGORY_COLS:
        if g[:2] in codes:
            return head
    if "OUTSIDER" in g or "CONTRACTOR" in g:
        return "outsider"
    return g or "UNASSIGNED"


def _rows(db, b, t) -> list[dict]:
    """Approved attendance of the date with work hours, in the det sheet's shape."""
    mech = {r.daily_atten_id: (r.codes or "").split(",") for r in db.execute(text("""
        SELECT e.daily_atten_id, GROUP_CONCAT(DISTINCT m.mech_code ORDER BY m.mech_code) AS codes
        FROM daily_ebmc_attendance e JOIN machine_mst m ON m.machine_id = e.mc_id
        WHERE e.branch_id = :b AND e.attendace_date = :t AND e.is_active = 1
        GROUP BY e.daily_atten_id"""), {"b": b, "t": t})}
    out = []
    for r in db.execute(text("""
        SELECT da.daily_atten_id, da.attendance_date AS wdate, IFNULL(sp.spell_code, '') AS wshift,
               IFNULL(sh.shift_name, '') AS main_shift, IFNULL(DATE_FORMAT(da.entry_time, '%H:%i'), '') AS wtime,
               o.emp_code AS ecode,
               IFNULL(CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.middle_name), ''),
                                NULLIF(TRIM(p.last_name), '')), '') AS ename,
               IFNULL(cm.cata_desc, '') AS egroup, IFNULL(d.dept_code, '') AS dept, IFNULL(d.dept_desc, '') AS dname,
               IFNULL(NULLIF(TRIM(g.occu_code), ''), CAST(g.designation_id AS CHAR)) AS ocp,
               IFNULL(g.desig, '') AS oname,
               CASE da.attendance_type WHEN 'R' THEN 'DUTY' WHEN 'O' THEN 'OT' WHEN 'C' THEN 'VOUCHER'
                    ELSE UPPER(IFNULL(da.attendance_type, '')) END AS work_type,
               IFNULL(da.idle_hours, 0) AS gp_hr,
               IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0) AS work_hr, IFNULL(us.name, '') AS userid
        FROM daily_attendance da
        JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
        LEFT JOIN hrms_ed_personal_details p ON p.eb_id = da.eb_id
        LEFT JOIN category_mst cm ON cm.cata_id = o.catagory_id
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
        LEFT JOIN spell_mst sp ON sp.spell_id = da.spell_id
        LEFT JOIN shift_mst sh ON sh.shift_id = sp.shift_id
        LEFT JOIN user_mst us ON us.user_id = da.created_by
        WHERE da.branch_id = :b AND da.attendance_date = :t AND da.is_active = 1
          AND CAST(da.status_id AS UNSIGNED) = 3
        ORDER BY d.dept_code, g.desig, o.emp_code"""), {"b": b, "t": t}):
        m = dict(r._mapping)
        m["work_hr"], m["gp_hr"] = float(m["work_hr"] or 0), float(m["gp_hr"] or 0)
        if m["work_hr"] <= 0:
            continue
        codes = mech.get(m["daily_atten_id"], [""])
        m["mch1"], m["mch2"] = codes[0], (codes[1] if len(codes) > 1 else "")
        m["grade"], m["hands"] = "MILL-WORKMEN", m["work_hr"] / 8.0
        m["ename"] = (m["ename"] or "").strip()
        out.append(m)
    return out


def _layout(rows):
    """(categories, cells, extra_rows): cells[label] = {(category, work type): hands} for every row label;
    extra_rows = (label, codes) of worked departments that are on no workbook row."""
    cats = [h for h, _ in CATEGORY_COLS]
    cats += sorted({col_of(r["egroup"]) for r in rows} - set(cats))
    placed = {c: label for label, codes in MILL_ROWS + FIN_ROWS + GODOWN_ROWS if codes for c in codes}
    names = {}
    for r in rows:
        if r["dept"] not in placed:
            names.setdefault(r["dept"], r["dname"])
    extra = [(f"{c}-{n}" if c else "(no department)", (c,)) for c, n in sorted(
        names.items(), key=lambda kv: (not kv[0].isdigit(), int(kv[0]) if kv[0].isdigit() else 0, kv[0]))]
    for label, (c,) in extra:
        placed[c] = label
    cells = {label: {} for label, _ in MILL_ROWS + FIN_ROWS + GODOWN_ROWS + tuple(extra)}
    for r in rows:
        line = cells[placed[r["dept"]]]
        k = (col_of(r["egroup"]), _wt(r["work_type"]))
        line[k] = line.get(k, 0.0) + r["hands"]
    fin = cells[FIN_LABEL]
    for label, _ in FIN_ROWS:
        for k, v in cells[label].items():
            fin[k] = fin.get(k, 0.0) + v
    return cats, cells, extra


def _sum(cells_list):
    out: dict = {}
    for cells in cells_list:
        for k, v in cells.items():
            out[k] = out.get(k, 0.0) + v
    return out


def _mill_labels(extra):
    """Labels of the rows that make Total Mill Hands (the finishing rows count through their total row)."""
    return [label for label, _ in MILL_ROWS] + [label for label, _ in extra]


def _figures(cells, extra, inputs):
    """The workbook's figures block: {name: value}."""
    f = lambda n: _f(inputs, n)  # noqa: E731
    mill = _sum(cells[x] for x in _mill_labels(extra))
    godown = _sum(cells[x] for x, _ in GODOWN_ROWS)
    workman = sum(v for (_, w), v in mill.items() if w in ("duty", "vch"))
    mill_hands = workman + sum(f(n) for n, _ in STAFF)
    godown_duty = sum(v for (_, w), v in godown.items() if w == "duty")
    total = mill_hands + sum(f(n) for n, _ in GODOWN_HANDS) + godown_duty
    wvg_total = f("weaving_prod") + f("gdn5_prod")
    return {"mill": mill, "godown": godown, "workman": workman, "mill_hands": mill_hands,
            "godown_duty": godown_duty, "total": total, "wvg_total": wvg_total,
            "per_mt": (total / wvg_total) if wvg_total else None}


# ─── Screen ────────────────────────────────────────────────────────────────


def hands_summary_ho(db, b, f, t, extra_filter, inputs=None):
    if inputs:
        save_inputs(db, b, t, inputs, NAMES)
    else:
        inputs = load_inputs(db, b, t, NAMES)
    rows = _rows(db, b, t)
    cats, cells, extra = _layout(rows)
    keys = {c: f"c{i}" for i, c in enumerate(cats)}
    fig = _figures(cells, extra, inputs)
    wvg, gdn5 = _f(inputs, "weaving_prod"), _f(inputs, "gdn5_prod")

    def per(v, by):
        return round(v / by, 2) if by else None  # hands per M.T.: 2 decimals

    def line(label, c, per_mt=True):
        d = {"dept": label}
        tot = dict.fromkeys((w for w, _ in WORK_TYPES), 0.0)
        for cat in cats:
            for w, _ in WORK_TYPES:
                v = c.get((cat, w), 0.0)
                d[f"{keys[cat]}_{w}"] = round(v, 3) if v else None
                tot[w] += v
        for w, _ in WORK_TYPES:
            d[f"t_{w}"] = round(tot[w], 3)
        d["hands"] = round(tot["duty"] + tot["vch"], 3)
        d["per_mt"] = per(d["hands"], wvg) if per_mt else None
        return d

    out = [line(label, cells[label]) for label in _mill_labels(extra)]
    out += [line("   " + label, cells[label], per_mt=False) for label, _ in FIN_ROWS]
    mill_line = line("Total Mill Hands", fig["mill"])
    godown_line = line("Total GODOWN Hands", fig["godown"], per_mt=False)
    out += [mill_line, godown_line]
    out += [line(label, cells[label], per_mt=False) for label, _ in GODOWN_ROWS]

    def hours(label, src):
        return {"dept": label, **{k: (round(v * 8, 3) if isinstance(v, float) else v) for k, v in src.items()
                                  if k not in ("dept", "per_mt")}}

    out += [hours("Mill Hands Total Hours", mill_line), hours("Godown Hands Total Hours", godown_line), {"dept": ""}]
    out.append({"dept": "Tot Wrkman Hnds", "hands": round(fig["workman"], 3), "per_mt": per(fig["workman"], wvg)})
    for n, label in STAFF:
        out.append({"dept": label, "hands": _f(inputs, n), "per_mt": per(_f(inputs, n), wvg)})
    out.append({"dept": "Mill Hands (workmen + staff)", "hands": round(fig["mill_hands"], 3),
                "per_mt": per(fig["mill_hands"], wvg)})
    for n, label in GODOWN_HANDS:
        out.append({"dept": label, "hands": _f(inputs, n), "per_mt": per(_f(inputs, n), gdn5)})
    out.append({"dept": "Godown Hands (Duty)", "hands": round(fig["godown_duty"], 3)})
    out.append({"dept": "Total Hands", "hands": round(fig["total"], 3), "per_mt": per(fig["total"], fig["wvg_total"])})
    out.append({"dept": ""})
    for n, label in PRODUCTION[:3]:
        out.append({"dept": label, "hands": _f(inputs, n)})
    out.append({"dept": "Total Weaving Production", "hands": round(fig["wvg_total"], 3)})
    out.append({"dept": "HANDS PER M.T.", "hands": round(fig["per_mt"], 2) if fig["per_mt"] is not None else None})
    for n, label in PRODUCTION[3:]:
        out.append({"dept": label, "hands": _f(inputs, n)})
    out.append({"dept": "Total Spg Prod", "hands": round(_f(inputs, "spg_warp") + _f(inputs, "spg_weft"), 3)})

    cols = [{"field": "dept", "headerName": "Department", "type": "text", "width": 260}]
    for c in cats + ["TOTAL"]:
        p = "t" if c == "TOTAL" else keys[c]
        cols += [{"field": f"{p}_{w}", "headerName": h, "type": "number", "width": 70, "group": c}
                 for w, h in WORK_TYPES]
    cols += [{"field": "hands", "headerName": "Total-Hnds", "type": "number", "width": 100},
             {"field": "per_mt", "headerName": "Hnds/M.T.", "type": "number", "width": 100, "decimals": 2}]
    company = _company(db, b)
    return cols, out, {"filename": f"Hands Summary Report HO {t:%d-%m-%Y}.xlsx", "mime": XLSX,
                       "base64": _workbook(company, t, rows, cats, cells, extra, inputs)}, \
        {n: inputs.get(n) for n in NAMES}


# ─── Excel ─────────────────────────────────────────────────────────────────


def _sheet_sum(ws, company, t, cats, cells, extra, inputs):
    L = get_column_letter
    ncat = len(cats)
    td = 2 + N * ncat                 # first TOTAL column (Duty); workbook: AL
    hc, pc = td + N, td + N + 1        # Total-Hnds (AO), Hnds/M.T. (AP)
    ws["A2"], ws["A3"], ws["A4"] = company, "HANDS SUMMARY REPORT", t
    ws["A4"].number_format = "dd/mm/yyyy"
    for a in ("A2", "A3", "A4"):
        ws[a].font = BOLD
    ws.merge_cells(start_row=4, start_column=2, end_row=4, end_column=td + N - 1)
    ws.merge_cells("A5:A6")
    ws["A5"] = "Department"
    for i, c in enumerate(cats + ["TOTAL"]):
        col = 2 + N * i
        ws.merge_cells(start_row=5, start_column=col, end_row=5, end_column=col + N - 1)
        ws.cell(5, col, c)
        for j, (_, h) in enumerate(WORK_TYPES):
            ws.cell(6, col + j, h)
    for col, h in ((hc, "Total-Hnds"), (pc, "Hnds/M.T. /SPG PROD")):
        ws.merge_cells(start_row=4, start_column=col, end_row=6, end_column=col)
        ws.cell(4, col, h)
    for row in ws.iter_rows(min_row=4, max_row=6, min_col=1, max_col=pc):
        for cell in row:
            cell.font, cell.alignment = BOLD, CENTER

    mill = _mill_labels(extra)
    first, last_mill = 7, 6 + len(mill)
    fin_first = last_mill + 1
    fin_last = fin_first + len(FIN_ROWS) - 1
    tot_mill, tot_gdn = fin_last + 1, fin_last + 2
    R = tot_gdn + 1                      # figures block (workbook row 31)
    gd_first = R + 14                    # godown rows (workbook row 45)
    gd_last = gd_first + len(GODOWN_ROWS) - 1
    hrs = gd_last + 1
    W, G5, WT = f"$B${R + 1}", f"$B${R + 2}", f"$B${R + 3}"  # weaving, 5 No. Gdn, total weaving production

    def values(r, label, c):
        ws.cell(r, 1, label)
        for i, cat in enumerate(cats):
            for j, (w, _) in enumerate(WORK_TYPES):
                v = c.get((cat, w))
                if v:
                    ws.cell(r, 2 + N * i + j, round(v, 3))

    def totals(r, per_mt):
        for j in range(N):
            ws.cell(r, td + j, "=" + "+".join(f"{L(2 + N * i + j)}{r}" for i in range(ncat)))
        ws.cell(r, hc, "=" + "+".join(f"{L(td + j)}{r}" for j in range(N)))
        ws.cell(r, pc, f"=IFERROR(ROUND({L(hc)}{r}/{W},2),0)" if per_mt else 0)

    fin_row = first + mill.index(FIN_LABEL)
    for k, label in enumerate(mill):
        r = first + k
        if label == FIN_LABEL:
            ws.cell(r, 1, label)
            for col in range(2, td):
                ws.cell(r, col, f"=SUM({L(col)}{fin_first}:{L(col)}{fin_last})")
        else:
            values(r, label, cells[label])
        totals(r, True)
    for k, (label, _) in enumerate(FIN_ROWS):
        values(fin_first + k, label, cells[label])
        totals(fin_first + k, False)
    for k, (label, _) in enumerate(GODOWN_ROWS):
        values(gd_first + k, label, cells[label])
        totals(gd_first + k, False)
    ws.cell(tot_mill, 1, "Total Mill Hands")
    ws.cell(tot_gdn, 1, "Total GODOWN Hands")
    for col in range(2, hc + 1):
        ws.cell(tot_mill, col, f"=SUM({L(col)}{first}:{L(col)}{last_mill})")
        ws.cell(tot_gdn, col, f"=SUM({L(col)}{gd_first}:{L(col)}{gd_last})")
    for r in (tot_mill, tot_gdn, fin_row):
        for col in range(1, pc + 1):
            ws.cell(r, col).font = BOLD
    _box(ws, 5, 1, tot_gdn, pc)
    _box(ws, gd_first, 1, gd_last, pc)

    # figures block, as the workbook: production on the left, workman / staff / godown hands on the right
    f = lambda n: _f(inputs, n)  # noqa: E731
    lab, val = td - 1, td + N - 1    # right block: label (merged 2 columns), value in the TOTAL VCH column
    left = [("Loom Run", f("loom_run")), ("Weaving Production.", f("weaving_prod")),
            ("5 No. Gdn. Production.", f("gdn5_prod")), ("Total Weaving Production", f"=B{R + 1}+B{R + 2}"),
            ("All Total Hands.", f"={L(val)}{R + 12}"), ("HANDS PER M.T.", f"=IFERROR(ROUND(B{R + 4}/B{R + 3},2),0)"),
            ("Spinning Prod:     WARP", f("spg_warp")), ("Spinning Prod:     WEFT", f("spg_weft")),
            ("Total Spg Prod", f"=B{R + 6}+B{R + 7}")]
    for k, (label, v) in enumerate(left):
        ws.cell(R + k, 1, label)
        ws.cell(R + k, 2, v)
    ws.cell(R + 5, 1).font = ws.cell(R + 5, 2).font = BOLD
    if td - 7 >= 3:  # "Mill Wvg Prd. / 5 No Gdn.Prd. / Total Prod." (AE:AH)
        for k, (label, v) in enumerate((("Mill Wvg Prd. ", f"=B{R + 1}"), ("5 No Gdn.Prd.", f"=B{R + 2}"),
                                        ("Total Prod.", f"={L(td - 4)}{R + 2}+{L(td - 4)}{R + 3}"))):
            ws.cell(R + 2 + k, td - 7, label)
            ws.cell(R + 2 + k, td - 4, v)
    right = [("Tot WrkmanHnds..", f"={L(hc)}{tot_mill}", None)]
    right += [(label, f(n), W) for n, label in STAFF]
    right.append(("Mill Hands/M.T.", f"=SUM({L(val)}{R}:{L(val)}{R + 6})", "sum"))
    right += [(label, f(n), G5) for n, label in GODOWN_HANDS]
    right.append(("Total Hands", f"={L(val)}{R + 7}+SUM({L(val)}{R + 8}:{L(val)}{R + 11})+{L(td)}{tot_gdn}", WT))
    for k, (label, v, by) in enumerate(right):
        r = R + k
        ws.merge_cells(start_row=r, start_column=lab, end_row=r, end_column=lab + 1)
        ws.cell(r, lab, label)
        ws.cell(r, val, v)
        if by == "sum":
            ws.cell(r, pc, f"=ROUND(SUM({L(pc)}{first}:{L(pc)}{r - 1}),2)")
        else:
            ws.cell(r, hc, f"={L(val)}{r}")
            ws.cell(r, pc, f"=IFERROR(ROUND({L(hc)}{r}/{by or W},2),0)")
    ws.cell(R + 12, lab).font = ws.cell(R + 12, val).font = BOLD

    ws.cell(hrs, 1, "Mill Hands Total Hours")
    ws.cell(hrs + 1, 1, "godown Hands Total Hours")
    ws.cell(hrs + 2, 1, "Grand Total Hours")
    for col in range(2, td + N):
        ws.cell(hrs, col, f"={L(col)}{tot_mill}*8")
        ws.cell(hrs + 1, col, f"={L(col)}{tot_gdn}*8")
        ws.cell(hrs + 2, col, f"={L(col)}{hrs}+{L(col)}{hrs + 1}")
    for col in range(1, td + N):
        ws.cell(hrs + 2, col).font = BOLD

    for row in range(7, ws.max_row + 1):  # hands per M.T.: 2 decimals
        ws.cell(row, pc).number_format = "0.00"
    ws.cell(R + 5, 2).number_format = "0.00"
    ws.column_dimensions["A"].width = 30
    for col in range(2, pc + 1):
        ws.column_dimensions[L(col)].width = 8
    ws.column_dimensions[L(hc)].width = 11
    ws.column_dimensions[L(pc)].width = 12
    ws.freeze_panes = "B7"


def _dept_key(code: str):
    return (not str(code).isdigit(), int(code) if str(code).isdigit() else 0, str(code))


def _workbook(company, t, rows, cats, cells, extra, inputs) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "sum"
    _sheet_sum(ws, company, t, cats, cells, extra, inputs)
    ws_det = wb.create_sheet("det")
    _sheet_det(ws_det, rows)
    ws_det["A1"] = f"Attendance downloaded time {datetime.now():%H:%M-%d/%m/%Y}"
    depts = sorted({(r["dept"] or "", r["dname"]) for r in rows}, key=lambda d: _dept_key(d[0]))
    _sheet_ocp(wb.create_sheet("ocp"), company, t, rows, depts,
               cat_of=lambda r: (r["egroup"] or "UNASSIGNED").strip(), cat_order=lambda c: (c[:2], c))
    buf = io.BytesIO()
    wb.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


def load(db, b, t) -> dict:
    return load_inputs(db, b, t, NAMES)
