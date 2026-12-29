"""Winsome Reports > Attendance Register > Hands Summary Report HO.

Follows the head-office workbook "Hands Summary Report HO.xlsx" (docs/), which has three sheets:
  sum  hands per worked department x employee category x Duty / VCH (OT in Duty), the TOTAL columns,
       Total-Hnds (Duty + VCH) and Hnds/M.T. (Total-Hnds / weaving production), "Total Mill Hands",
       the production and staff figures typed on the page, and the total hours (hands x 8);
  det  every attendance row of the day in the legacy AttendanceReport columns;
  ocp  per department, hands per occupation x category.
The page shows the "sum" table; the download is the three-sheet workbook. The typed figures are saved per
branch and date (hands_summary_ho_input) when the report runs with any box filled, and are used, and put
back in the boxes, when it runs with all boxes empty.

Hands = work hours (working - idle) / 8 of the approved web attendance (daily_attendance, via _atten), as
the workbook's ocp cells (=16/8). Duty = attendance types R and O (OT shows in Duty: the workbook's OT
column is left out), VCH = anything else.
The workbook is North Brook's: its 01-Permanent ... 15-LPF columns become Winsome's categories (fixed
CATEGORIES first, then any other category met that day) and its godown rows, godown hands and
5 No. Gdn production are left out (Winsome has no godowns). Production, loom run and staff counts are
not in the attendance: the page asks for them (INPUTS).
"""
import base64
import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.sql import text

from src.hrms.winsomereports._common import _col, _num, spec
from src.hrms.winsomereports.attendance import _atten

CATEGORIES = ("PERMANENT", "SPECIAL BADLI", "CASUAL-1", "CASUAL-2", "CASUAL-3", "RETIRE", "OUTSIDER")
# OT hours count in the Duty column (user, 2026-12-21: "duty and ot will show in duty col only"); the
# workbook's OT column is left out.
WORK_TYPES = (("duty", "Duty"), ("vch", "VCH"))
N = len(WORK_TYPES)  # columns per category
# (name, label) of the figures typed on the page; production in M.T.
PRODUCTION = (("loom_run", "Loom Run"), ("weaving_prod", "Weaving Production (M.T.)"),
              ("spg_warp", "Spinning Prod: WARP"), ("spg_weft", "Spinning Prod: WEFT"))
STAFF = (("staff", "Staff"), ("clerk", "Clerk"), ("watch_ward", "Watch & Ward"), ("others_staff", "Others Staff"),
         ("security_vch", "Security Vch"), ("contract_hands", "Contra. Mill Hands"))
INPUTS = [{"name": n, "label": label} for n, label in PRODUCTION + STAFF]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _wt(work_type: str) -> str:
    return "duty" if work_type in ("DUTY", "OT") else "vch"


def _cat(r) -> str:
    return (r["egroup"] or "UNASSIGNED").upper()


def _data(db, b, t):
    """Attendance rows of the day with hands > 0, the category columns, and the department rows: every
    worker department of the branch plus any other department worked that day, in code order."""
    rows = [{**r, "hands": r["work_hr"] / 8.0} for r in _atten(db, b, t, t) if r["work_hr"] > 0]
    cats = list(CATEGORIES) + sorted({_cat(r) for r in rows} - set(CATEGORIES))
    depts = {str(d.dept_code): d.dept_desc for d in db.execute(text("""
        SELECT dept_code, dept_desc FROM dept_mst
        WHERE branch_id = :b AND IFNULL(Worker_staff, 1) <> 2 AND dept_code REGEXP '^[0-9]+$'"""), {"b": b})}
    for r in rows:
        depts.setdefault(r["dept"] or "", r["dname"] or "(no department)")
    order = sorted(depts, key=lambda c: (not c.isdigit(), int(c) if c.isdigit() else 0, c))
    return rows, cats, [(c, depts[c]) for c in order]


def _summary(rows, cats, depts):
    """{dept_code: {(cat, wt): hands}} of the sum sheet."""
    out = {c: {} for c, _ in depts}
    for r in rows:
        cell = out[r["dept"] or ""]
        k = (_cat(r), _wt(r["work_type"]))
        cell[k] = cell.get(k, 0.0) + r["hands"]
    return out


def _f(inputs: dict, name: str) -> float:
    return float(inputs.get(name) or 0)


NAMES = [i["name"] for i in INPUTS]


def load_inputs(db, b, t, names=NAMES) -> dict:
    """Saved figures of the date ({} when none are saved). `names` = the report's input names (table columns)."""
    r = db.execute(text(f"SELECT {', '.join(names)} FROM hands_summary_ho_input "
                        "WHERE branch_id = :b AND entry_date = :t"), {"b": b, "t": t}).mappings().first()
    return {n: (float(r[n]) if r[n] is not None else None) for n in names} if r else {}


def save_inputs(db, b, t, inputs: dict, names=NAMES) -> None:
    """Store the figures typed for the date, replacing what was saved (an empty box saves as empty)."""
    vals = {n: inputs.get(n) for n in names}
    db.execute(text(f"""
        INSERT INTO hands_summary_ho_input (branch_id, entry_date, {', '.join(names)})
        VALUES (:b, :t, {', '.join(':' + n for n in names)})
        ON DUPLICATE KEY UPDATE {', '.join(f'{n} = VALUES({n})' for n in names)}"""), {"b": b, "t": t, **vals})
    db.commit()


# ─── Screen ────────────────────────────────────────────────────────────────


def hands_summary_ho(db, b, f, t, extra, inputs=None):
    if inputs:
        save_inputs(db, b, t, inputs)
    else:
        inputs = load_inputs(db, b, t)
    rows, cats, depts = _data(db, b, t)
    summ = _summary(rows, cats, depts)
    keys = {c: f"c{i}" for i, c in enumerate(cats)}
    wvg = _f(inputs, "weaving_prod")

    def per_mt(v):
        return round(v / wvg, 2) if wvg else None  # hands per M.T.: 2 decimals

    def line(label, cells):
        d = {"dept": label}
        tot = dict.fromkeys((w for w, _ in WORK_TYPES), 0.0)
        for c in cats:
            for w, _ in WORK_TYPES:
                v = cells.get((c, w), 0.0)
                d[f"{keys[c]}_{w}"] = round(v, 3) if v else None
                tot[w] += v
        for w, _ in WORK_TYPES:
            d[f"t_{w}"] = round(tot[w], 3)
        d["hands"] = round(tot["duty"] + tot["vch"], 3)
        d["per_mt"] = per_mt(d["hands"])
        return d

    out = [line(f"{c}-{n}" if c else n, summ[c]) for c, n in depts]
    mill = {}
    for cells in summ.values():
        for k, v in cells.items():
            mill[k] = mill.get(k, 0.0) + v
    total = line("Total Mill Hands", mill)
    out.append(total)
    hours = {"dept": "Mill Hands Total Hours",
             **{k: (round(v * 8, 3) if isinstance(v, float) else v) for k, v in total.items()
                if k not in ("dept", "per_mt")}}
    out.append(hours)
    out.append({"dept": ""})
    workman = total["hands"]
    out.append({"dept": "Tot Wrkman Hnds", "hands": workman, "per_mt": per_mt(workman)})
    staff_total = 0.0
    for n, label in STAFF:
        v = _f(inputs, n)
        staff_total += v
        out.append({"dept": label, "hands": v, "per_mt": per_mt(v)})
    all_hands = workman + staff_total
    out.append({"dept": "Total Hands", "hands": round(all_hands, 3), "per_mt": per_mt(all_hands)})
    out.append({"dept": ""})
    for n, label in PRODUCTION:
        out.append({"dept": label, "hands": _f(inputs, n)})
    out.append({"dept": "Total Spg Prod", "hands": _f(inputs, "spg_warp") + _f(inputs, "spg_weft")})
    out.append({"dept": "HANDS PER M.T.", "hands": per_mt(all_hands)})

    cols = [_col("dept", "Department", width=230)]
    for c in cats + ["TOTAL"]:
        p = "t" if c == "TOTAL" else keys[c]
        cols += [{**_num(f"{p}_{w}", h, 70), "group": c} for w, h in WORK_TYPES]
    cols += [_num("hands", "Total-Hnds", 100), {**_num("per_mt", "Hnds/M.T.", 100), "decimals": 2}]
    company = _company(db, b)
    return cols, out, {"filename": f"Hands Summary Report HO {t:%d-%m-%Y}.xlsx", "mime": XLSX,
                       "base64": _workbook(company, t, rows, cats, depts, summ, inputs)}, \
        {n: inputs.get(n) for n in NAMES}


def _company(db, b) -> str:
    r = db.execute(text("""SELECT c.co_name FROM branch_mst br JOIN co_mst c ON c.co_id = br.co_id
                           WHERE br.branch_id = :b"""), {"b": b}).first()
    return (r[0] if r else "") or ""


# ─── Excel ─────────────────────────────────────────────────────────────────

BOLD = Font(bold=True)
THIN = Side(style="thin")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _box(ws, r1, c1, r2, c2):
    for row in ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2):
        for cell in row:
            cell.border = BOX


def _sheet_sum(ws, company, t, cats, depts, summ, inputs):
    L = get_column_letter
    ncat = len(cats)
    td = 2 + N * ncat                      # first TOTAL column (Duty)
    hc, pc = td + N, td + N + 1             # Total-Hnds, Hnds/M.T.
    ws["A2"], ws["A3"], ws["A4"] = company, "HANDS SUMMARY REPORT", t.strftime("%d/%m/%Y")
    for a in ("A2", "A3", "A4"):
        ws[a].font = BOLD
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

    first = 7
    last = first + len(depts) - 1
    # rows of the figures block, fixed below the department rows
    total_row, hours_row = last + 1, last + 2
    blk = hours_row + 2
    wvg_cell = f"$B${blk + 1}"

    def row_formulas(r):
        for j in range(N):
            parts = "+".join(f"{L(2 + N * i + j)}{r}" for i in range(ncat))
            ws.cell(r, td + j, f"={parts}")
        ws.cell(r, hc, "=" + "+".join(f"{L(td + j)}{r}" for j in range(N)))
        ws.cell(r, pc, f"=IFERROR(ROUND({L(hc)}{r}/{wvg_cell},2),0)")

    for k, (code, name) in enumerate(depts):
        r = first + k
        ws.cell(r, 1, f"{code}-{name}" if code else name)
        for i, c in enumerate(cats):
            for j, (w, _) in enumerate(WORK_TYPES):
                v = summ[code].get((c, w))
                if v:
                    ws.cell(r, 2 + N * i + j, round(v, 3))
        row_formulas(r)
    ws.cell(total_row, 1, "Total Mill Hands").font = BOLD
    ws.cell(hours_row, 1, "Mill Hands Total Hours").font = BOLD
    for col in range(2, pc):
        ws.cell(total_row, col, f"=SUM({L(col)}{first}:{L(col)}{last})").font = BOLD
        ws.cell(hours_row, col, f"={L(col)}{total_row}*8")
    ws.cell(total_row, pc, f"=IFERROR(ROUND({L(hc)}{total_row}/{wvg_cell},2),0)").font = BOLD
    _box(ws, 5, 1, hours_row, pc)

    # left block: production (typed on the page)
    f = lambda n: _f(inputs, n)  # noqa: E731
    left = [("Loom Run", f("loom_run")), ("Weaving Production.", f("weaving_prod")),
            ("All Total Hands.", None), ("HANDS PER M.T.", None),
            ("Spinning Prod:     WARP", f("spg_warp")), ("Spinning Prod:     WEFT", f("spg_weft")),
            ("Total Spg Prod", f"=B{blk + 4}+B{blk + 5}")]
    # right block: workman and staff hands, as the workbook's AK:AP block
    right = [("Tot WrkmanHnds..", f"={L(hc)}{total_row}")] + [(label, f(n)) for n, label in STAFF]
    total_hands_row = blk + len(right)
    right.append(("Total Hands", f"=SUM({L(td + N - 1)}{blk}:{L(td + N - 1)}{total_hands_row - 1})"))
    for k, (label, v) in enumerate(left):
        ws.cell(blk + k, 1, label)
        if v is not None:
            ws.cell(blk + k, 2, v)
    ws.cell(blk + 2, 2, f"={L(td + N - 1)}{total_hands_row}")
    ws.cell(blk + 3, 2, f"=IFERROR(ROUND(B{blk + 2}/B{blk + 1},2),0)")
    for k, (label, v) in enumerate(right):
        r = blk + k
        ws.merge_cells(start_row=r, start_column=td - 1, end_row=r, end_column=td)
        ws.cell(r, td - 1, label)
        ws.cell(r, td + N - 1, v)
        ws.cell(r, hc, f"={L(td + N - 1)}{r}")
        ws.cell(r, pc, f"=IFERROR(ROUND({L(hc)}{r}/{wvg_cell},2),0)")
    ws.cell(total_hands_row, td - 1).font = BOLD
    ws.cell(blk + 3, 1).font = BOLD

    for row in range(7, ws.max_row + 1):  # hands per M.T.: 2 decimals
        ws.cell(row, pc).number_format = "0.00"
    ws.cell(blk + 3, 2).number_format = "0.00"
    ws.column_dimensions["A"].width = 26
    for col in range(2, pc + 1):
        ws.column_dimensions[L(col)].width = 8
    ws.column_dimensions[L(hc)].width = 11
    ws.column_dimensions[L(pc)].width = 12
    ws.freeze_panes = "B7"


DET_COLS = (("ECODE", "ecode", 9), ("ENAME", "ename", 27), ("GRADE", "grade", 16), ("EGROUP", "egroup", 18),
            ("SUBGROUP", None, 11), ("WDATE", "wdate", 11), ("MAINSHIFT", "main_shift", 11),
            ("WSHIFT", "wshift", 8), ("WTIME", "wtime", 8), ("WORK_HR", "work_hr", 9),
            ("GATEPASS_HR", "gp_hr", 13), ("WORK_TYPE", "work_type", 12), ("DEPT_CODE", "dept", 11),
            ("DEPTNAME", "dname", 19), ("OCP_CODE", "ocp", 10), ("OCPNAME", "oname", 39),
            ("MCH1_CODE", "mch1", 12), ("MCH2_CODE", "mch2", 11), ("JOB1_CODE", None, 11), ("USERID", "userid", 12))


def _sheet_det(ws, rows):
    ws["A1"] = f"Attendance downloaded time {datetime.now():%H:%M-%d/%m/%Y}"
    for j, (h, _, w) in enumerate(DET_COLS):
        c = ws.cell(2, 2 + j, h)
        c.font = BOLD
        ws.column_dimensions[get_column_letter(2 + j)].width = w
    srt = sorted(rows, key=lambda r: (int(r["dept"]) if str(r["dept"]).isdigit() else 9999, r["oname"], str(r["ecode"])))
    for i, r in enumerate(srt):
        for j, (h, k, _) in enumerate(DET_COLS):
            v = r.get(k) if k else None
            if h in ("MCH1_CODE", "MCH2_CODE", "JOB1_CODE") and not v:
                v = -1  # legacy marks "no machine / job" with -1
            elif h == "SUBGROUP":
                v = None
            elif h in ("DEPT_CODE", "OCP_CODE") and str(v).isdigit():
                v = int(v)  # numbers, as on the workbook
            c = ws.cell(3 + i, 2 + j, v)
            if h == "WDATE":
                c.number_format = "dd/mm/yyyy"
    ws.freeze_panes = "B3"


def _sheet_ocp(ws, company, t, rows, depts, cat_of=None, cat_order=None):
    """Per department (in `depts` order), hands per occupation x category; categories = those met in the rows,
    in `cat_order` order (default: CATEGORIES first, then by name). cat_of(row) = the row's category."""
    L = get_column_letter
    cat_of = cat_of or _cat
    met = {cat_of(r) for r in rows}
    cats = sorted(met, key=cat_order) if cat_order else \
        [c for c in CATEGORIES if c in met] + sorted(met - set(CATEGORIES))
    ws["A1"], ws["A2"] = company, f"DATE :{t:%d/%m/%Y}"
    ws["A1"].font = ws["A2"].font = BOLD
    tc = 3 + len(cats)  # TOTAL column
    r = 3
    for code, name in depts:
        mine = [x for x in rows if (x["dept"] or "") == code]
        if not mine:
            continue
        ws.cell(r, 1, f"DEPT : {name}").font = BOLD
        r += 1
        head = r
        for j, h in enumerate(["OCP_CODE", "OCCUPATION", *cats, "TOTAL"]):
            c = ws.cell(r, 1 + j, h)
            c.font, c.alignment = BOLD, CENTER
        r += 1
        ocps: dict = {}
        for x in mine:
            line = ocps.setdefault((str(x["ocp"]), x["oname"]), {})
            line[cat_of(x)] = line.get(cat_of(x), 0.0) + x["work_hr"] + x.get("night_hr", 0.0)  # night: NBJCL
        top = r
        for (ocp, oname), line in sorted(ocps.items(), key=lambda kv: (int(kv[0][0]) if kv[0][0].isdigit() else 0, kv[0][1])):
            ws.cell(r, 1, int(ocp) if ocp.isdigit() else ocp)
            ws.cell(r, 2, oname)
            for j, c in enumerate(cats):
                if line.get(c):
                    ws.cell(r, 3 + j, f"={round(line[c], 3):g}/8")  # hours / 8, as the workbook writes it
            ws.cell(r, tc, f"=SUM({L(3)}{r}:{L(tc - 1)}{r})")
            r += 1
        ws.cell(r, 2, "TOTAL").font = BOLD
        for col in range(3, tc + 1):
            ws.cell(r, col, f"=SUM({L(col)}{top}:{L(col)}{r - 1})").font = BOLD
        _box(ws, head, 1, r, tc)
        r += 2
    ws.column_dimensions["A"].width = 11
    ws.column_dimensions["B"].width = 39
    for col in range(3, tc + 1):
        ws.column_dimensions[L(col)].width = 14


def _workbook(company, t, rows, cats, depts, summ, inputs) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "sum"
    _sheet_sum(ws, company, t, cats, depts, summ, inputs)
    _sheet_det(wb.create_sheet("det"), rows)
    _sheet_ocp(wb.create_sheet("ocp"), company, t, rows, depts)
    buf = io.BytesIO()
    wb.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


REPORTS = {"attendanceRegister": {
    "handsSummaryReportHo": spec("Hands Summary Report HO", hands_summary_ho, dates="single", span="day",
                                 inputs=INPUTS, load_inputs=load_inputs, save_inputs=save_inputs),
}}
