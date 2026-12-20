SET NOCOUNT ON; SET XACT_ABORT ON;
DECLARE @def nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID('dbo.SP_PF_Insert_Settlement'));
DECLARE @old nvarchar(200) = N'IF @SP_FromDate >= ''01/04/2025'' and @SP_ToDate <= ''31/03/2026''';
IF CHARINDEX(@old, @def) = 0 BEGIN RAISERROR('IF line not found - aborting, nothing changed',16,1); RETURN; END
IF OBJECT_ID('dbo.SP_PF_Insert_Settlement_20261130') IS NOT NULL BEGIN RAISERROR('Backup already exists - aborting',16,1); RETURN; END
DECLARE @bak nvarchar(max) = STUFF(@def, CHARINDEX(N'[SP_PF_Insert_Settlement]', @def), LEN(N'[SP_PF_Insert_Settlement]'), N'[SP_PF_Insert_Settlement_20261130]');
DECLARE @new nvarchar(max) = REPLACE(@def, @old, N'IF @SP_FromDate >= ''01/04/2025''  -- 20261130: upper limit removed so 2026-27+ posts');
SET @new = STUFF(@new, CHARINDEX(N'CREATE', @new), 6, N'ALTER');
BEGIN TRAN;
  EXEC (@bak);
  EXEC (@new);
COMMIT;
SELECT name, create_date, modify_date FROM sys.objects WHERE name LIKE 'SP_PF_Insert_Settlement%' ORDER BY name;
SELECT CASE WHEN OBJECT_DEFINITION(OBJECT_ID('dbo.SP_PF_Insert_Settlement')) LIKE '%IF @SP_FromDate >= ''01/04/2025''  -- 20261130%' THEN 'LIVE: fixed' ELSE 'LIVE: NOT fixed' END live,
       CASE WHEN OBJECT_DEFINITION(OBJECT_ID('dbo.SP_PF_Insert_Settlement_20261130')) LIKE '%<= ''31/03/2026''%' THEN 'BACKUP: original' ELSE 'BACKUP: ??' END bak;
