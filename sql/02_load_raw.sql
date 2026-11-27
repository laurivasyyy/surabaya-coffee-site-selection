/* =====================================================================
   02_load_raw.sql
   Purpose : load the located places and district population exactly as they are
   Source  : the UTF-16 copies in data/interim/sql_load/ (made by src/export_for_sql.py)
   Before  : python src/export_for_sql.py
             docker cp data/interim/sql_load/. sql_server_container:/var/opt/mssql/import/
   ===================================================================== */

USE surabaya_coffee;
GO

-- Load settings used by every BULK INSERT below:
--   DATAFILETYPE = 'widechar' : files are UTF-16 copies from src/export_for_sql.py
--                               (SQL Server on Linux has no CODEPAGE, and reads UTF-8 with an old DOS code page)
--   ROWTERMINATOR = '\n'      : in widechar mode on Linux this is one UTF-16 line feed ('0x0a' is read as one byte)

DROP TABLE IF EXISTS raw.places_located;
CREATE TABLE raw.places_located (
    place_key            NVARCHAR(50),
    name                 NVARCHAR(400),
    category             NVARCHAR(200),
    reviews              NVARCHAR(50),
    address              NVARCHAR(600),
    plus_code            NVARCHAR(50),
    price_band           NVARCHAR(100),
    status_at_collection NVARCHAR(100),
    n_search_batches     NVARCHAR(50),
    lat                  NVARCHAR(50),
    lng                  NVARCHAR(50),
    method               NVARCHAR(50),
    street               NVARCHAR(200),
    street_diag_km       NVARCHAR(50),
    street_type          NVARCHAR(50),
    precision_tier       NVARCHAR(50),
    kecamatan            NVARCHAR(100),
    kecamatan_source     NVARCHAR(50)
);

BULK INSERT raw.places_located
FROM '/var/opt/mssql/import/places_located.csv'
WITH (
    FORMAT = 'CSV',
    DATAFILETYPE = 'widechar',
    FIRSTROW = 2,
    FIELDQUOTE = '"',
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '\n',
    TABLOCK
);

DROP TABLE IF EXISTS raw.population_kecamatan;
CREATE TABLE raw.population_kecamatan (
    kecamatan  NVARCHAR(100),
    population NVARCHAR(50),
    population_year NVARCHAR(10)
);

BULK INSERT raw.population_kecamatan
FROM '/var/opt/mssql/import/population_kecamatan.csv'
WITH (
    FORMAT = 'CSV',
    DATAFILETYPE = 'widechar',
    FIRSTROW = 2,
    FIELDQUOTE = '"',
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '\n',
    TABLOCK
);

-- One row per place and kecamatan; a place on a street crossing kecamatan borders is split by the street's share.
DROP TABLE IF EXISTS raw.places_kecamatan_weights;
CREATE TABLE raw.places_kecamatan_weights (
    place_key        NVARCHAR(50),
    kecamatan        NVARCHAR(100),
    weight           NVARCHAR(50),
    kecamatan_source NVARCHAR(50)
);

BULK INSERT raw.places_kecamatan_weights
FROM '/var/opt/mssql/import/places_kecamatan_weights.csv'
WITH (
    FORMAT = 'CSV',
    DATAFILETYPE = 'widechar',
    FIRSTROW = 2,
    FIELDQUOTE = '"',
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '\n',
    TABLOCK
);

SELECT 'raw.places_located' AS table_name, COUNT(*) AS row_count FROM raw.places_located
UNION ALL
SELECT 'raw.population_kecamatan', COUNT(*) FROM raw.population_kecamatan
UNION ALL
SELECT 'raw.places_kecamatan_weights', COUNT(*) FROM raw.places_kecamatan_weights;

SELECT
    (SELECT COUNT(*) FROM raw.places_located WHERE kecamatan_source LIKE '%' + CHAR(13) + '%')         AS places_cr,
    (SELECT COUNT(*) FROM raw.population_kecamatan WHERE population_year LIKE '%' + CHAR(13) + '%')   AS population_cr,
    (SELECT COUNT(*) FROM raw.places_kecamatan_weights WHERE kecamatan_source LIKE '%' + CHAR(13) + '%') AS weights_cr;

SELECT TOP (5) place_key, name, reviews, price_band, precision_tier
FROM raw.places_located
ORDER BY place_key;
