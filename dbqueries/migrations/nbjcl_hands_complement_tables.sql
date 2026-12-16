-- Layout tables of NBJCL Reports > Attendance Register > Daily Shift Wise Hands
-- (legacy workbook "DLY HAND.xlsx": sheet FINAL = rows / sections, sheet CATMAST = category abbreviations).
-- Target: nbjcl only. Seeds the NBJCL mill (branch 87) exactly as the workbook lays it out.
--
--   hands_complement_section_mst  sections in print order, each closed by total_label (NULL = no total row)
--   hands_complement_row_mst      the report rows of a section; is_default = 1 takes unmapped departments
--   hands_complement_dept_map     department -> row
--   hands_complement_cata_map     category -> column abbreviation (col_order = column position) and an
--                                 optional row that overrides the department (CONTRACTOR -> 303)
--
-- Rollback:
--   DROP TABLE hands_complement_cata_map;
--   DROP TABLE hands_complement_dept_map;
--   DROP TABLE hands_complement_row_mst;
--   DROP TABLE hands_complement_section_mst;

CREATE TABLE hands_complement_section_mst (
    section_id    INT NOT NULL AUTO_INCREMENT,
    branch_id     INT NOT NULL,
    section_order INT NOT NULL,
    total_label   VARCHAR(60) NULL,
    active        INT NOT NULL DEFAULT 1,
    PRIMARY KEY (section_id),
    KEY ix_hcs_branch (branch_id, section_order)
);

CREATE TABLE hands_complement_row_mst (
    row_id     INT NOT NULL AUTO_INCREMENT,
    section_id INT NOT NULL,
    row_code   VARCHAR(10) NOT NULL,
    row_name   VARCHAR(60) NOT NULL,
    row_order  INT NOT NULL,
    is_default INT NOT NULL DEFAULT 0,
    active     INT NOT NULL DEFAULT 1,
    PRIMARY KEY (row_id),
    KEY ix_hcr_section (section_id, row_order),
    CONSTRAINT fk_hcr_section FOREIGN KEY (section_id) REFERENCES hands_complement_section_mst (section_id)
);

CREATE TABLE hands_complement_dept_map (
    dept_id INT NOT NULL,
    row_id  INT NOT NULL,
    PRIMARY KEY (dept_id),
    CONSTRAINT fk_hcd_dept FOREIGN KEY (dept_id) REFERENCES dept_mst (dept_id),
    CONSTRAINT fk_hcd_row FOREIGN KEY (row_id) REFERENCES hands_complement_row_mst (row_id)
);

CREATE TABLE hands_complement_cata_map (
    cata_id   BIGINT NOT NULL,
    abbr      VARCHAR(20) NULL,
    col_order INT NULL,
    row_id    INT NULL,
    PRIMARY KEY (cata_id),
    CONSTRAINT fk_hcc_cata FOREIGN KEY (cata_id) REFERENCES category_mst (cata_id),
    CONSTRAINT fk_hcc_row FOREIGN KEY (row_id) REFERENCES hands_complement_row_mst (row_id)
);

-- ── Sections and rows (sheet FINAL) ─────────────────────────────────────────
INSERT INTO hands_complement_section_mst (branch_id, section_order, total_label) VALUES
    (87, 1, 'TOTAL :'), (87, 2, 'Sub Total :'), (87, 3, 'Monthly & Others Total :'), (87, 4, NULL);

INSERT INTO hands_complement_row_mst (section_id, row_code, row_name, row_order, is_default)
SELECT s.section_id, v.row_code, v.row_name, v.row_order, v.is_default
  FROM hands_complement_section_mst s
  JOIN (
        SELECT 1 sec, '101' row_code, '101 - JUTE' row_name, 10 row_order, 0 is_default
  UNION ALL SELECT 1, '102', '102 - BATCHING', 20, 0
  UNION ALL SELECT 1, '103', '103 - PREPARING', 30, 0
  UNION ALL SELECT 1, '104', '104 - SPINNING', 40, 0
  UNION ALL SELECT 1, '105', '105 - WINDING', 50, 0
  UNION ALL SELECT 1, '106', '106 - BEAMING', 60, 0
  UNION ALL SELECT 1, '107', '107 - WEAVING', 70, 0
  UNION ALL SELECT 1, '108', '108 - FINISHING', 80, 0
  UNION ALL SELECT 1, '110', '110 - SEWING', 90, 0
  UNION ALL SELECT 1, '112', '112 - MILL MECH', 100, 0
  UNION ALL SELECT 1, '113', '113 - FACT MECH', 110, 0
  UNION ALL SELECT 1, '114', '114 - ENGG.', 120, 0
  UNION ALL SELECT 1, '115', '115 - ELCTRIC', 130, 0
  UNION ALL SELECT 2, '201', '201 - CLERK', 10, 0
  UNION ALL SELECT 2, '202', '202 - Durwans', 20, 0
  UNION ALL SELECT 2, '203', '203 - S.Q.C.', 30, 0
  UNION ALL SELECT 2, '204', '204 - Others', 40, 1
  UNION ALL SELECT 2, '205', '205 - Supervisor', 50, 0
  UNION ALL SELECT 3, '301', '301 - Sec./V', 10, 0
  UNION ALL SELECT 3, '117', '117 - D/Labour', 20, 0
  UNION ALL SELECT 4, '303', '303 - Cont.Labour (P/Rated)', 10, 0
  ) v ON v.sec = s.section_order
 WHERE s.branch_id = 87;

-- ── Departments of the NBJCL mill -> rows (by dept_code) ────────────────────
INSERT INTO hands_complement_dept_map (dept_id, row_id)
SELECT d.dept_id, r.row_id
  FROM dept_mst d
  JOIN (
        SELECT '01' dept_code, '101' row_code UNION ALL SELECT '90', '101'
  UNION ALL SELECT '02', '102' UNION ALL SELECT '81', '102' UNION ALL SELECT '85', '102'
  UNION ALL SELECT '03', '103'
  UNION ALL SELECT '04', '104' UNION ALL SELECT '82', '104' UNION ALL SELECT '86', '104'
  UNION ALL SELECT '05', '105' UNION ALL SELECT '83', '105' UNION ALL SELECT '87', '105'
  UNION ALL SELECT '07', '106'
  UNION ALL SELECT '30', '107' UNION ALL SELECT '32', '107' UNION ALL SELECT '33', '107'
  UNION ALL SELECT '46', '107' UNION ALL SELECT '88', '107' UNION ALL SELECT '321', '107'
  UNION ALL SELECT '12', '108' UNION ALL SELECT '91', '108' UNION ALL SELECT '92', '108' UNION ALL SELECT '93', '108'
  UNION ALL SELECT '10', '110' UNION ALL SELECT '11', '110' UNION ALL SELECT '70', '110'
  UNION ALL SELECT '80', '110' UNION ALL SELECT '89', '110' UNION ALL SELECT '106', '110'
  UNION ALL SELECT '13', '112'
  UNION ALL SELECT '14', '113'
  UNION ALL SELECT '16', '114' UNION ALL SELECT '43', '114' UNION ALL SELECT '104', '114'
  UNION ALL SELECT '17', '115'
  UNION ALL SELECT '125', '201' UNION ALL SELECT 'CLERK', '201'
  UNION ALL SELECT '41', '202' UNION ALL SELECT '110', '202' UNION ALL SELECT '116', '202' UNION ALL SELECT '126', '202'
  UNION ALL SELECT '49', '203' UNION ALL SELECT '122', '203'
  UNION ALL SELECT '47', '301' UNION ALL SELECT '120', '301'
  ) m ON m.dept_code = d.dept_code
  JOIN hands_complement_row_mst r ON r.row_code = m.row_code
  JOIN hands_complement_section_mst s ON s.section_id = r.section_id AND s.branch_id = d.branch_id
 WHERE d.branch_id = 87;

-- ── Categories -> abbreviations (sheet CATMAST), column order as on sheet FINAL ──
INSERT INTO hands_complement_cata_map (cata_id, abbr, col_order, row_id)
SELECT c.cata_id, m.abbr, m.col_order,
       (SELECT r.row_id FROM hands_complement_row_mst r
          JOIN hands_complement_section_mst s ON s.section_id = r.section_id AND s.branch_id = c.branch_id
         WHERE r.row_code = m.row_code)
  FROM category_mst c
  JOIN (
        SELECT '01' cata_code, 'PR.' abbr, 10 col_order, NULL row_code
  UNION ALL SELECT '02', 'PR.', 10, NULL
  UNION ALL SELECT '03', 'PF', 20, NULL
  UNION ALL SELECT '08', 'PF', 20, NULL
  UNION ALL SELECT '07', 'T', 30, NULL
  UNION ALL SELECT '15', 'T', 30, NULL
  UNION ALL SELECT '05', 'RB', 40, NULL
  UNION ALL SELECT '04', 'EXT', 60, NULL
  UNION ALL SELECT '09', 'EXT', 60, NULL
  UNION ALL SELECT '12', 'EXT', 60, NULL
  UNION ALL SELECT '14', 'EXT', 60, NULL
  UNION ALL SELECT '13', 'V1', 70, NULL
  UNION ALL SELECT '81', 'K', 90, NULL
  UNION ALL SELECT '82', NULL, NULL, '303'
  ) m ON m.cata_code = c.cata_code
 WHERE c.branch_id = 87;
