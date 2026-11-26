/* =====================================================================
   01_create_database.sql
   Purpose : create the project database and its three layers
   Source  : (none)
   ===================================================================== */

IF DB_ID('surabaya_coffee') IS NULL
    CREATE DATABASE surabaya_coffee;
GO

USE surabaya_coffee;
GO

IF SCHEMA_ID('raw') IS NULL EXEC('CREATE SCHEMA raw;');
IF SCHEMA_ID('clean') IS NULL EXEC('CREATE SCHEMA clean;');
IF SCHEMA_ID('mart') IS NULL EXEC('CREATE SCHEMA mart;');

SELECT name AS schema_name
FROM sys.schemas
WHERE name IN ('raw', 'clean', 'mart')
ORDER BY name;
