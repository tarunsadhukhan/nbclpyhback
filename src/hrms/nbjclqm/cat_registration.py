"""NBJCL Query Manager > Registration (legacy OQCN 1). See core.py for the conventions.

Legacy read the attendance app's face photos from EmpImage (+ Server for the photo URL, OUSR for the users).
Faces are now registered in VoWERP: employee_face_mst (eb_id, photo_html = the JPEG itself, updated_by -> user_mst,
updated_date_time), the same source as src/hrms/nbjclreports/registration.py.
"""

from src.hrms.nbjclqm.core import Param, Query

QUERIES: list[Query] = [
    Query(1, "Worker List With Photo", (
        Param("Grade", "Grade", options="SELECT Grade, Grade AS EGrade FROM PayOEMP GROUP BY Grade ORDER BY Grade"),
        Param("EGroup", "EGroup", options="SELECT EGroup, EGroup AS EGrade FROM PayOEMP GROUP BY EGroup ORDER BY EGroup"),
        Param("SubGroup", "SubGroup",
              options="SELECT SubGroup, SubGroup AS EGrade FROM PayOEMP GROUP BY SubGroup ORDER BY SubGroup"),
        Param("ECode", "ECode"),
        Param("EName", "EName Like"),
        Param("UserID", "UserID", options="""
            SELECT CAST(u.user_id AS CHAR), u.name FROM user_mst u
            WHERE u.user_id IN (SELECT updated_by FROM employee_face_mst WHERE active = 1)
            ORDER BY u.user_id"""),
    ), note=(
        "Photos are now registered in VoWERP and stored in the database, not on the legacy photo server, so "
        "Imageurl, DeviceID and entry_id are blank; userid is the VoWERP user who registered the face."), sql="""
        SELECT T1.ECode, T1.EName, T1.Grade, T1.EGroup, T1.SubGroup, T1.Active, IFNULL(u.name, '') AS userid,
               '' AS DeviceID, '' AS entry_id, T0.updated_date_time AS ImageDate, '' AS Imageurl
        FROM employee_face_mst T0
        JOIN hrms_ed_official_details o ON o.eb_id = T0.eb_id AND o.active = 1 AND o.branch_id = :branch_id
        JOIN PayOEMP T1 ON T1.ECode = o.emp_code COLLATE utf8mb4_unicode_ci
        LEFT JOIN user_mst u ON u.user_id = T0.updated_by
        WHERE T0.active = 1 AND T1.ECode <> ''
          AND (T1.Grade = :Grade OR :Grade = '')
          AND (T1.EGroup = :EGroup OR :EGroup = '')
          AND (T1.SubGroup = :SubGroup OR :SubGroup = '')
          AND (T1.ECode = :ECode OR :ECode = '')
          AND (T1.EName LIKE CONCAT(:EName, '%') OR :EName = '')
          AND (CAST(T0.updated_by AS CHAR) LIKE :UserID OR :UserID = '')
        ORDER BY T1.Grade, T1.EGroup, T1.SubGroup, T1.ECode"""),
]
